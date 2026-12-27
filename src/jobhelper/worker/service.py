"""Runs the worker in a thread of its own while the window stays free (SPEC.md Section 17.6).

The worker belongs to the loop of that thread. The window reads the newest snapshot, and every
button hands its action to the loop, so two threads never change the worker at the same time.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from jobhelper import __version__
from jobhelper.shared.checks import Check
from jobhelper.shared.config import (
    WORKER_DEFAULTS,
    ConfigError,
    WorkerConfig,
    load_worker_config,
    shipped_settings,
)
from jobhelper.shared.exchange import ExchangeError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_text
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.build import make_worker, run_worker
from jobhelper.worker.checks import ENGINE_NAMES, engine_problem, run_checks
from jobhelper.worker.context import Context
from jobhelper.worker.runner import LAST_SUCCESS, Worker
from jobhelper.worker.settings import save_settings

PUBLISH_SECONDS = 0.5
LOOK_SECONDS = 5  # How often the window's list of waiting requests is read again.
RETRY_SECONDS = 10
ANSWER_SECONDS = 2
STOP_SECONDS = 15

REQUEST_NAMES = {
    "batch": "New jobs",
    "profile": "Resume details",
    "employer_list": "List of companies",
}

Snapshot = dict[str, Any]
WorkerMaker = Callable[[WorkerConfig, WorkerFolders], Worker]


@dataclass(frozen=True)
class Problem:
    """Why there is no worker now. ``retry`` means that it can go away by itself."""

    text: str
    retry: bool


class WorkerService:
    def __init__(
        self,
        folders: WorkerFolders,
        options: dict[str, Any] | None = None,
        make: WorkerMaker = make_worker,
    ) -> None:
        """``options`` come from the command line. They count for this run and are not saved."""
        self.folders = folders
        self._options = dict(options or {})
        self._make = make
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)
        self._ready = threading.Event()
        self._task: asyncio.Task[None] | None = None
        self._changed = asyncio.Event()
        self._saving = threading.Lock()
        self._worker: Worker | None = None
        self._problem: Problem | None = None
        self._accepting = True
        self._stopping: set[str] = set()  # Requests that the Helper is cancelling.
        self._folder_found = True
        self._waiting: list[Snapshot] = []
        self._last_success: Snapshot | None = None
        self._next_look = 0.0
        self._seen = (False, 0)  # A request that starts or ends changes the lists.
        self._config, self._config_problem = self._read_config()
        self._snapshot = self._describe()

    # --- For the window, from any thread --------------------------------------------------

    def start(self) -> None:
        self._thread.start()
        self._ready.wait()

    def stop(self) -> None:
        """A request that is running keeps its checkpoint and goes on next time."""
        if self._thread.is_alive() and self._task is not None:
            with suppress(RuntimeError):  # The loop can end at the same moment.
                self._loop.call_soon_threadsafe(self._task.cancel)
            self._thread.join(STOP_SECONDS)
        elif not self._ready.is_set():
            self._loop.close()  # It was never started.

    @property
    def snapshot(self) -> Snapshot:
        """The newest state. It is replaced as a whole and never changed."""
        return self._snapshot

    @property
    def config(self) -> WorkerConfig:
        return self._config

    @property
    def is_working(self) -> bool:
        """Newer than the snapshot, because the question before closing depends on it."""
        worker = self._worker
        return worker is not None and worker.current is not None

    def pause(self, on: bool) -> None:
        def act() -> None:
            self._accepting = not on
            if self._worker:
                self._worker.accept(not on)

        self._do(act)

    def cancel(self, request_id: str) -> None:
        def act() -> None:
            if self._worker:
                self._stopping.add(request_id)
                self._worker.cancel(request_id)

        self._do(act)

    def start_request(self, request_id: str) -> None:
        self._do(lambda: self._worker.start(request_id) if self._worker else None)

    def retry(self) -> None:
        """Try again now. The Helper may also have corrected the settings file by hand."""
        config, problem = self._read_config()

        def act() -> None:
            if self._problem:
                self._config, self._config_problem = config, problem
            self._changed.set()
            if self._worker:
                self._worker.resume()

        self._do(act)

    def take_claude(self) -> None:
        """Dad pressed "Connect Claude" in the app on this laptop, so it should do the work now."""
        try:
            self.folders.claude_connected.unlink()
        except OSError:
            return
        log_event("claude_connected")
        if self._config.engine.name == "claude":
            self.retry()
            return
        try:
            self.save({"engine": {"name": "claude"}})
        except (ConfigError, OSError) as error:  # The window shows what is wrong with the file.
            log_event("settings_not_saved", error=error)

    def look_again(self) -> None:
        """After a test, so that the sign-in state in the window is new too."""
        self._do(lambda: self._worker.look_now() if self._worker else None)

    def save(self, changes: dict[str, Any]) -> None:
        """New settings start at once, or after the request that is running."""
        with self._saving:
            save_settings(self.folders.config, changes)
            for table, value in changes.items():
                self._forget_option(table, value)
            config, problem = self._read_config()
        log_event("settings_saved")

        def act() -> None:
            self._config, self._config_problem = config, problem
            self._changed.set()
            if self._worker:
                self._worker.retire()

        self._do(act)

    def test(self) -> list[Check]:
        """Takes some seconds. It uses an engine of its own, not the one that is working."""
        config, problem = self._read_config()
        checks = asyncio.run(run_checks(config, self.folders))
        if problem:
            checks.insert(0, Check("Settings", "problem", problem))
        self.look_again()
        return checks

    # --- Settings -------------------------------------------------------------------------

    def _read_config(self) -> tuple[WorkerConfig, str | None]:
        try:
            return load_worker_config(self.folders.config, self._options), None
        except ConfigError as error:
            # The window still opens with the usual settings and says what is wrong.
            return WorkerConfig.model_validate(shipped_settings(WORKER_DEFAULTS)), str(error)

    def _forget_option(self, table: str, value: Any) -> None:
        """What the Helper chooses in the window is newer than the command line."""
        option = self._options.get(table)
        if isinstance(option, dict) and isinstance(value, dict):
            self._options[table] = {k: v for k, v in option.items() if k not in value}
        else:
            self._options.pop(table, None)

    @property
    def _holds_samples(self) -> bool:
        """Dad's real requests must not get made-up jobs without anybody noticing."""
        by_hand = bool(self._config.exchange_folder) and "exchange_folder" not in self._options
        return self._config.engine.name == "mock" and by_hand

    # --- The worker's own thread ----------------------------------------------------------

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._task = self._loop.create_task(self._main())
        self._ready.set()
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            log_event("worker_stopped")
        finally:
            self._loop.close()

    async def _main(self) -> None:
        publishing = asyncio.ensure_future(self._publish_often())
        try:
            while True:
                await self._work()
        finally:
            publishing.cancel()
            await asyncio.gather(publishing, return_exceptions=True)

    async def _work(self) -> None:
        """Make one worker and run it until the settings change or something goes wrong."""
        self._changed.clear()
        try:
            if self._config_problem:
                raise ConfigError(self._config_problem)
            config = self._config
            if self._holds_samples:
                config = config.model_copy(update={"automatic": False})
            worker = self._make(config, self.folders)
            worker.accepting = self._accepting
            worker.exchange.set_up()
        except ConfigError as error:
            await self._wait(Problem(str(error), retry=False))
            return
        except (ExchangeError, OSError) as error:
            await self._wait(self._folder_problem(error))
            return
        old, self._worker, self._problem, self._next_look = self._worker, worker, None, 0
        self._continue_from(old, worker)
        try:
            await run_worker(worker, once=False)
        except (ExchangeError, OSError) as error:
            self._worker = None
            await self._wait(self._folder_problem(error))
        except Exception as error:
            log_event("worker_failed", error=error)
            self._worker = None
            await self._wait(Problem("The worker stopped by mistake. It starts again.", retry=True))

    @staticmethod
    def _continue_from(old: Worker | None, new: Worker) -> None:
        """Other settings are no reason to forget a pause or a button that was pressed."""
        if old is None:
            return
        new.started, new.refused = old.started, old.refused
        if new.engine.name == old.engine.name:
            new.pause = old.pause

    async def _wait(self, problem: Problem) -> None:
        self._problem = problem
        self._worker = None
        with suppress(TimeoutError):
            await asyncio.wait_for(self._changed.wait(), RETRY_SECONDS if problem.retry else None)

    def _folder_problem(self, error: Exception) -> Problem:
        log_event("exchange_unavailable", error=error)
        if isinstance(error, ExchangeError) and error.code == "update_needed":
            return Problem("Dad's app is newer. Install the newest Job Helper Worker.", retry=True)
        text = "The shared folder cannot be used. Start OneDrive or Google Drive, or choose it"
        return Problem(f"{text} again.", retry=True)

    def _do(self, action: Callable[[], object]) -> None:
        """Run an action on the worker's loop, and wait a moment so that the window shows it."""
        done = threading.Event()

        def act() -> None:
            try:
                action()
                self._next_look = 0
                self._publish()
            finally:
                done.set()

        try:
            self._loop.call_soon_threadsafe(act)
        except RuntimeError:
            return  # The program is closing.
        done.wait(ANSWER_SECONDS)

    # --- The snapshot ---------------------------------------------------------------------

    async def _publish_often(self) -> None:
        while True:
            try:
                self._publish()
            except Exception as error:  # A wrong display must not stop the work.
                log_event("snapshot_failed", error=error)
            await asyncio.sleep(PUBLISH_SECONDS)

    def _publish(self) -> None:
        worker = self._worker
        seen = (worker.current is not None, worker.ended) if worker else (False, 0)
        if time.monotonic() >= self._next_look or seen != self._seen:
            self._next_look = time.monotonic() + LOOK_SECONDS
            self._seen = seen
            self._look()
        self._snapshot = self._describe()

    def _look(self) -> None:
        """The slower part: files in the shared folder and on this computer."""
        self._last_success = _read_last_success(self.folders.root / LAST_SUCCESS)
        worker = self._worker
        if worker is None:
            self._waiting = []
            return
        self._folder_found = worker.exchange.root.is_dir()
        with suppress(OSError):
            self._waiting = [
                {
                    "id": request.request_id,
                    "name": REQUEST_NAMES[request.type],
                    "sent_at": utc_text(request.created_at),
                    "starts_alone": worker.starts_alone(request),
                }
                for request in worker.waiting()
            ]

    def _describe(self) -> Snapshot:
        worker, config = self._worker, self._config
        state, text = self._state()
        running = self._running(worker.current) if worker and worker.current else None
        running_id = running["id"] if running else None
        free = worker is not None and worker.accepting and worker.pause is None
        return {
            "version": __version__,
            "state": state,
            "text": text,
            "running": running,
            "accepting": self._accepting,
            "can_retry": bool((worker and worker.pause) or self._problem),
            "waiting": [item for item in self._waiting if item["id"] != running_id],
            "can_start": free and running is None,
            "engine": self._engine(worker),
            "folder": self._folder(),
            "holds_samples": self._holds_samples,
            "settings_wait": worker is not None and worker.retired and running is not None,
            "last_success": self._last_success,
            "settings": config.model_dump(mode="json", exclude={"exchange_folder"}),
        }

    def _state(self) -> tuple[str, str]:
        worker = self._worker
        if self._problem:
            return "problem", self._problem.text
        if worker is None:
            return "starting", "The worker is starting."
        if worker.current:
            if not self._accepting:
                return "running", "Working. No new request starts after this one."
            return "running", "Working on a request."
        if not self._folder_found:
            return "problem", "The shared folder cannot be found."
        if not self._accepting:
            return "paused", "Paused. New requests wait until you continue."
        if worker.pause:
            text = engine_problem(worker.engine.name, worker.pause.code)
            return "problem", f"Work is paused and saved. {text}"
        if any(not item["starts_alone"] for item in self._waiting):
            return "idle", "A request is waiting. Press Start to run it."
        return "idle", "Ready. Waiting for requests from Dad's app."

    def _running(self, context: Context) -> Snapshot:
        progress = self._worker.progress if self._worker else None
        saved = context.checkpoint.state
        request = context.request
        return {
            "id": request.request_id,
            "name": REQUEST_NAMES[request.type],
            "stage": progress.message if progress else "Getting ready",
            "stage_number": progress.stage_number if progress else None,
            "stage_count": progress.stage_count if progress else None,
            "counts": saved.counts.model_dump() if request.type == "batch" else None,
            "seconds": round(context.elapsed_seconds),
            "ai_calls": saved.ai_calls,
            "warnings": list(saved.warnings),
            "cancelling": request.request_id in self._stopping,
        }

    def _engine(self, worker: Worker | None) -> Snapshot:
        name = self._config.engine.name
        health = worker.health if worker and worker.engine.name == name else None
        if name == "mock":
            state, text = "sample", "Sample data. All jobs are made up."
        elif worker and worker.pause:
            state, text = "problem", engine_problem(name, worker.pause.code)
        elif health is None:
            state, text = "unknown", 'Press "Test connection" to check it.'
        elif health.ready:
            state, text = "ready", f"{ENGINE_NAMES[name]} is signed in and ready."
        else:
            state, text = "problem", engine_problem(name, health.code)
        retry_at: datetime | None = worker.pause.until if worker and worker.pause else None
        return {"state": state, "text": text, "retry_at": utc_text(retry_at) if retry_at else None}

    def _folder(self) -> Snapshot:
        path = self._config.exchange_folder
        if not path:
            text = (
                "No folder is chosen. Sample data uses a folder of its own."
                if self._config.engine.name == "mock"
                else "Choose the folder that you share with Dad's laptop."
            )
            return {"path": "", "state": "none", "text": text}
        if self._worker is not None and self._folder_found:
            return {"path": path, "state": "ready", "text": "Found. Requests come from here."}
        return {"path": path, "state": "problem", "text": "This folder cannot be used now."}


def _read_last_success(path: Path) -> Snapshot | None:
    try:
        saved = json.loads(path.read_bytes())
        return {
            "at": str(saved["at"]),
            "name": REQUEST_NAMES[saved["type"]],
            "engine": ENGINE_NAMES[saved["engine"]],
        }
    except (OSError, ValueError, KeyError, TypeError):
        return None

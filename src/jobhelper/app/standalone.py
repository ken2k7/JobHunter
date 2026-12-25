"""Runs the worker inside the app, for development and emergencies (SPEC.md Section 4.3)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jobhelper.shared.config import ConfigError, load_worker_config
from jobhelper.shared.exchange import POLL_SECONDS
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import WorkerFolders

if TYPE_CHECKING:
    from jobhelper.worker.runner import Worker

SAMPLE_POLL_SECONDS = 0.5
STOP_SECONDS = 15


async def _wait_briefly(seconds: float) -> None:
    """Sample data should not need ten seconds to be noticed. Other waits stay the same."""
    await asyncio.sleep(SAMPLE_POLL_SECONDS if seconds == POLL_SECONDS else seconds)


class LocalWorker:
    """The real worker with the real exchange protocol, in its own thread."""

    def __init__(self, folder: Path, data: Path, *, sample: bool, scenario: str | None) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        folders = WorkerFolders(data) if sample else WorkerFolders.default()
        changes: dict[str, Any] = {"exchange_folder": str(folder)}
        if sample:
            changes["engine"] = {"name": "mock", "scenario": scenario or "success"}
            changes["limits"] = {"batches_per_day": 20}
        try:
            # Dad's installer does not contain the worker, so it is loaded only here.
            from jobhelper.worker.main import make_worker, run_worker
        except ImportError as error:
            raise ConfigError("Standalone mode needs the worker parts of Job Helper.") from error
        self._worker: Worker = make_worker(load_worker_config(folders.config, changes), folders)
        if sample:
            self._worker.sleep = _wait_briefly
        self._run_worker = run_worker
        self._loop = asyncio.new_event_loop()
        self._task: asyncio.Task[None] | None = None
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._task = self._loop.create_task(self._run_worker(self._worker, once=False))
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            log_event("local_worker_stopped")
        except Exception as error:
            log_event("local_worker_failed", error=error)
        finally:
            self._loop.close()

    def start(self) -> None:
        # Dad's side needs this folder to be ready from its first moment.
        self._worker.exchange.set_up()
        self._thread.start()

    def stop(self) -> None:
        """A search that is running keeps its checkpoint and goes on next time."""
        if self._thread.is_alive() and self._task is not None:
            self._loop.call_soon_threadsafe(self._task.cancel)
            self._thread.join(STOP_SECONDS)

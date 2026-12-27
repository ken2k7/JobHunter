"""Takes requests from the exchange folder and runs them one at a time (Sections 8 and 11)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from jobhelper import __version__
from jobhelper.shared.config import WorkerConfig
from jobhelper.shared.engines.base import (
    PAUSING_ERRORS,
    AIEngine,
    CancelToken,
    EngineError,
    EngineHealth,
)
from jobhelper.shared.exchange import (
    KEEP_AFTER_ACK,
    POLL_SECONDS,
    ExchangeError,
    WorkerExchange,
    build_result_zip,
)
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    FINISHED_STATES,
    Heartbeat,
    RequestEnvelope,
    StatusFile,
    utc_now,
    utc_text,
)
from jobhelper.shared.paths import WorkerFolders, write_atomic
from jobhelper.worker.checkpoint import (
    Checkpoint,
    delete_old_checkpoints,
    engine_of_checkpoint,
    mixes_samples,
)
from jobhelper.worker.context import Context, LimitReachedError
from jobhelper.worker.power import stay_awake

HEARTBEAT_SECONDS = 60
PAUSE_FOR = timedelta(minutes=30)
RATE_LIMIT_PAUSE = timedelta(minutes=15)

LAST_SUCCESS = "last-success.json"

# What Dad reads while his search waits.
SAVED = "Your search is saved."
PAUSED = {
    "usage_exhausted": f"The AI has reached its limit for now. {SAVED} It continues by itself, "
    "often within a few hours.",
    "not_signed_in": f"The AI needs to be connected again. {SAVED} It continues after that.",
}

FinalState = Literal["ready", "partial", "failed", "cancelled"]


class NothingFinishedError(Exception):
    """The request ended without anything useful. ``message`` is shown to Dad."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Stage:
    id: str
    message: str  # What Dad sees, Section 11.
    run: Callable[[Context], Awaitable[None]]


@dataclass(frozen=True)
class Plan:
    """The stages for one request type, and how to turn saved work into result files."""

    stages: Sequence[Stage]
    collect: Callable[[Context], Mapping[str, bytes]]


@dataclass(frozen=True)
class Pause:
    code: str
    until: datetime


@dataclass
class Worker:
    """Belongs to one event loop. Other threads must hand their calls to that loop."""

    exchange: WorkerExchange
    folders: WorkerFolders
    config: WorkerConfig
    engine: AIEngine
    plans: Mapping[str, Plan]
    services: Any = None
    clock: Callable[[], datetime] = utc_now
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    current: Context | None = field(default=None, init=False)
    pause: Pause | None = field(default=None, init=False)
    accepting: bool = field(default=True, init=False)
    engine_ready: bool = field(default=False, init=False)
    health: EngineHealth | None = field(default=None, init=False)
    progress: StatusFile | None = field(default=None, init=False)
    ended: int = field(default=0, init=False)  # Requests that stopped, finished or not.
    retired: bool = field(default=False, init=False)
    started: set[str] = field(default_factory=set, init=False)  # By hand, with Start.
    refused: set[str] = field(default_factory=set, init=False)  # Cancelled on this laptop.
    _wake: asyncio.Event = field(default_factory=asyncio.Event, init=False)
    _news: asyncio.Event = field(default_factory=asyncio.Event, init=False)

    # --- Main loop ------------------------------------------------------------------------

    async def run_forever(self) -> None:
        self.exchange.set_up()
        heartbeat = asyncio.ensure_future(self._heartbeat_loop())
        try:
            while not self.retired:
                self._wake.clear()
                try:
                    worked = await self.run_next()
                    self.clean_up()
                except (OSError, ExchangeError) as error:
                    # The shared folder can disappear for a moment while it syncs.
                    log_event("exchange_unavailable", error=error)
                    worked = False
                if not worked:
                    await self._rest(POLL_SECONDS, self._wake)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat

    async def _heartbeat_loop(self) -> None:
        while True:
            self._news.clear()
            with suppress(OSError):
                await self.beat()
            await self._rest(HEARTBEAT_SECONDS, self._news)

    async def _rest(self, seconds: float, signal: asyncio.Event) -> None:
        """Wait, but only until the signal comes."""
        waits = [asyncio.ensure_future(self.sleep(seconds)), asyncio.ensure_future(signal.wait())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    async def beat(self) -> None:
        # A request can start before the first check, for example after a restart.
        if self.current is None or self.health is None:
            self.health = await self.engine.check()
            self.engine_ready = self.health.ready
        paused = self.pause is not None or not self.accepting
        self.exchange.write_heartbeat(
            Heartbeat(
                worker_version=__version__,
                at=self.clock(),
                state="running" if self.current else "paused" if paused else "idle",
                engine=self.engine.name,
                engine_ready=self.engine_ready and self.pause is None,
                current_request_id=self.current.request.request_id if self.current else None,
            )
        )

    # --- What the Helper can do -----------------------------------------------------------

    def look_now(self) -> None:
        """Do not wait for the next look at the folder, and tell Dad's app the news."""
        self._wake.set()
        self._news.set()

    def resume(self) -> None:
        """The Helper fixed the problem, or wants to try again now."""
        self.pause = None
        self.look_now()

    def accept(self, on: bool) -> None:
        """Off means that no request starts. A request that is running goes on."""
        self.accepting = on
        self.look_now()

    def start(self, request_id: str) -> None:
        """Run a waiting request, also when automatic starting is off."""
        self.started.add(request_id)
        self.look_now()

    def cancel(self, request_id: str) -> None:
        """Stop this request, running or waiting. Its checkpoint stays for 14 days."""
        self.refused.add(request_id)
        if self.current and self.current.request.request_id == request_id:
            self.current.cancel.cancel()
        self.look_now()

    def retire(self) -> None:
        """End ``run_forever`` after the current request, so that new settings can start."""
        self.retired = True
        self.look_now()

    # --- Choosing work --------------------------------------------------------------------

    def _is_open(self, request: RequestEnvelope) -> bool:
        status = self.exchange.read_status(request.request_id)
        if status and status.state in FINISHED_STATES:
            return False
        return self.exchange.acknowledgement(request.request_id) is None

    def _is_cancelled(self, request: RequestEnvelope) -> bool:
        request_id = request.request_id
        return request_id in self.refused or self.exchange.is_cancelled(request_id)

    def starts_alone(self, request: RequestEnvelope) -> bool:
        """``False`` means that the Helper has to press Start."""
        if self.config.automatic or request.request_id in self.started:
            return True
        # Work that has begun always goes on, as the window promises before it closes. But a real
        # search must not go on with sample data.
        begun_with = engine_of_checkpoint(self.folders.work, request.request_id)
        return begun_with is not None and not mixes_samples(begun_with, self.engine.name)

    def waiting(self) -> list[RequestEnvelope]:
        """Requests that have not run yet or are paused, oldest first."""
        running = self.current.request.request_id if self.current else None
        return [
            request
            for request in self.exchange.requests()
            if request.request_id != running
            and self._is_open(request)
            and not self._is_cancelled(request)
        ]

    async def run_next(self) -> bool:
        """Handle one request. ``False`` means there was nothing to do."""
        if self.pause and self.clock() >= self.pause.until:
            self.pause = None
        for request in self.exchange.requests():
            if self._handle_repackage(request):
                return True
            if not self._is_open(request):
                continue
            if self._is_cancelled(request):
                self._finish(request, "cancelled", "This search was cancelled.")
                return True
            if self.pause or not self.accepting or not self.starts_alone(request):
                continue
            if self._over_daily_limit(request):
                self._finish(
                    request,
                    "failed",
                    f"Only {self.config.limits.batches_per_day} searches can run each day. "
                    "Please try again tomorrow.",
                    code="daily_limit",
                )
                return True
            await self.run_request(request)
            return True
        return False

    def _handle_repackage(self, request: RequestEnvelope) -> bool:
        """Dad's app could not open the ZIP, so publish the saved copy again."""
        ack = self.exchange.acknowledgement(request.request_id)
        saved = self.folders.work / request.request_id / "result.zip"
        marker = saved.with_name("repackaged.txt")
        if ack is None or ack.result != "repackage" or not saved.is_file():
            return False
        stamp = ack.at.isoformat()
        if marker.is_file() and marker.read_text(encoding="utf-8") == stamp:
            return False
        self.exchange.write_result(request.request_id, saved.read_bytes())
        write_atomic(marker, stamp.encode())
        log_event("result_packaged_again", request_id=request.request_id)
        return True

    def _over_daily_limit(self, request: RequestEnvelope) -> bool:
        if request.type != "batch":
            return False
        path = self.folders.root / "daily.json"
        today = self.clock().astimezone().date().isoformat()
        try:
            saved = json.loads(path.read_bytes())
            started = list(saved["requests"]) if saved["date"] == today else []
        except (OSError, ValueError, KeyError, TypeError):
            started = []
        begun = engine_of_checkpoint(self.folders.work, request.request_id) is not None
        if request.request_id in started or begun:
            return False
        if len(started) >= self.config.limits.batches_per_day:
            return True
        started.append(request.request_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, json.dumps({"date": today, "requests": started}).encode())
        return False

    # --- Running one request --------------------------------------------------------------

    async def run_request(self, request: RequestEnvelope) -> None:
        plan = self.plans[request.type]
        checkpoint = Checkpoint.open(
            self.folders.work, request, self.clock(), engine=self.engine.name
        )
        cancel = CancelToken(lambda: self._is_cancelled(request))
        context = Context(
            request=request,
            config=self.config,
            engine=self.engine,
            checkpoint=checkpoint,
            cancel=cancel,
            clock=self.clock,
            monotonic=self.monotonic,
            sleep=self.sleep,
            services=self.services,
        )
        self.current = context
        log_event("request_started", request_id=request.request_id, type=request.type)
        try:
            context.save()  # From here on the request has begun.
            with stay_awake():
                await self._run_stages(context, plan)
        except asyncio.CancelledError:
            # The worker closes. The next start goes on from here.
            with suppress(OSError):
                context.save()
            raise
        except EngineError as error:
            if error.code == "cancelled":
                self._finish(request, "cancelled", "This search was cancelled.", context=context)
            elif error.code in PAUSING_ERRORS or error.code == "rate_limited":
                self._pause(context, error)
            else:
                log_event("request_failed", request_id=request.request_id, code=error.code)
                self._finish(
                    request,
                    "failed",
                    "This search didn't finish.",
                    code=error.code,
                    context=context,
                )
        except NothingFinishedError as error:
            self._finish(request, "failed", error.message, code=error.code, context=context)
        except OSError as error:
            # A missing stage can come from an older version. The next look starts this one again.
            if isinstance(error, FileNotFoundError) and self._starts_over(context):
                return
            # Disk or shared-folder trouble. Keep the checkpoint and try again later.
            context.checkpoint.state.elapsed_seconds = context.elapsed_seconds
            raise
        except Exception as error:
            log_event("request_failed", request_id=request.request_id, error=error)
            if not self._starts_over(context):
                self._finish(
                    request,
                    "failed",
                    "This search didn't finish.",
                    code="unexpected",
                    context=context,
                )
        finally:
            self.current = None
            self.progress = None
            self.ended += 1
            self._news.set()  # Dad's app should not wait a minute to see that this is over.

    def _starts_over(self, context: Context) -> bool:
        """Once, when this program was updated in the middle of a search."""
        started_over = context.checkpoint.start_over(self.clock())
        if started_over:
            log_event("request_starts_over", request_id=context.request.request_id)
        return started_over

    async def _run_stages(self, context: Context, plan: Plan) -> None:
        state = context.checkpoint.state
        total = len(plan.stages)
        self._write_status(context, "accepted", None, total, "Getting ready")
        for number, stage in enumerate(plan.stages, start=1):
            if stage.id in state.completed:
                continue
            context.cancel.raise_if_cancelled()

            def report(stage: Stage = stage, number: int = number) -> None:
                self._write_status(context, "running", (stage.id, number), total, stage.message)

            context.report = report
            report()
            try:
                await stage.run(context)
            except LimitReachedError as error:
                # Stages catch this themselves when they have something to keep.
                context.limit_reached(error)
                raise NothingFinishedError(
                    "limit_reached", "This search took too long and found nothing in time."
                ) from error
            state.completed.append(stage.id)
            context.save()
            log_event("stage_finished", stage=stage.id, seconds=round(context.elapsed_seconds))
        context.cancel.raise_if_cancelled()
        final: Literal["ready", "partial"] = "partial" if state.incomplete else "ready"
        data = build_result_zip(
            request_id=context.request.request_id,
            kind=context.request.type,
            state=final,
            engine=self.engine.name,
            files=plan.collect(context),
        )
        write_atomic(context.checkpoint.folder / "result.zip", data)
        self.exchange.write_result(context.request.request_id, data)
        self._finish(context.request, final, "Finished", context=context)

    def _write_status(
        self,
        context: Context,
        state: Literal["accepted", "running"],
        stage: tuple[str, int] | None,
        total: int,
        message: str,
    ) -> None:
        saved = context.checkpoint.state
        self.progress = StatusFile(
            request_id=context.request.request_id,
            state=state,
            stage=stage[0] if stage else None,
            stage_number=stage[1] if stage else None,
            stage_count=total,
            message=message,
            counts=saved.counts,
            warnings=saved.warnings,
            updated_at=self.clock(),
        )
        self.exchange.write_status(self.progress)

    def _pause(self, context: Context, error: EngineError) -> None:
        """Keep the request and its checkpoint. Work continues later from the same stage."""
        context.save()
        wait = RATE_LIMIT_PAUSE if error.code == "rate_limited" else PAUSE_FOR
        self.pause = Pause(error.code, error.retry_at or self.clock() + wait)
        self.engine_ready = False
        log_event("worker_paused", code=error.code, request_id=context.request.request_id)
        self.exchange.write_status(
            StatusFile(
                request_id=context.request.request_id,
                state="accepted",
                message=PAUSED.get(error.code, f"{SAVED} It will continue soon."),
                counts=context.checkpoint.state.counts,
                warnings=context.checkpoint.state.warnings,
                error_code=error.code,
                updated_at=self.clock(),
            )
        )

    def _finish(
        self,
        request: RequestEnvelope,
        state: FinalState,
        message: str,
        *,
        code: str | None = None,
        context: Context | None = None,
    ) -> None:
        saved = context.checkpoint.state if context else None
        if context and saved:
            saved.finished = state
            context.save()
        status = StatusFile(
            request_id=request.request_id,
            state=state,
            message=message,
            error_code=code,
            updated_at=self.clock(),
        )
        if saved:
            status.counts, status.warnings = saved.counts, saved.warnings
        self.exchange.write_status(status)
        self.refused.discard(request.request_id)
        log_event("request_finished", request_id=request.request_id, state=state)
        if state in ("ready", "partial"):
            success = {
                "at": utc_text(self.clock()),
                "type": request.type,
                "engine": self.engine.name,
            }
            write_atomic(self.folders.root / LAST_SUCCESS, json.dumps(success).encode())

    # --- Tidying --------------------------------------------------------------------------

    def clean_up(self) -> None:
        """Delete only this side's files, 14 days after the end of each request."""
        acknowledged: dict[str, datetime] = {}
        for request in self.exchange.requests():
            ack = self.exchange.acknowledgement(request.request_id)
            if ack and ack.result == "imported":
                acknowledged[request.request_id] = ack.at
        for request_id in self.exchange.clean_up():
            acknowledged.setdefault(request_id, self.clock() - KEEP_AFTER_ACK)
        delete_old_checkpoints(self.folders.work, self.clock(), acknowledged)

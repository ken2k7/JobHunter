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
)
from jobhelper.shared.paths import WorkerFolders, write_atomic
from jobhelper.worker.checkpoint import Checkpoint, delete_old_checkpoints
from jobhelper.worker.context import Context, LimitReachedError
from jobhelper.worker.power import stay_awake

HEARTBEAT_SECONDS = 60
PAUSE_FOR = timedelta(minutes=30)
RATE_LIMIT_PAUSE = timedelta(minutes=15)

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

    # --- Main loop ------------------------------------------------------------------------

    async def run_forever(self) -> None:
        self.exchange.set_up()
        heartbeat = asyncio.ensure_future(self._heartbeat_loop())
        try:
            while True:
                try:
                    worked = await self.run_next()
                    self.clean_up()
                except (OSError, ExchangeError) as error:
                    # The shared folder can disappear for a moment while it syncs.
                    log_event("exchange_unavailable", error=error)
                    worked = False
                if not worked:
                    await self.sleep(POLL_SECONDS)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat

    async def _heartbeat_loop(self) -> None:
        while True:
            with suppress(OSError):
                await self.beat()
            await self.sleep(HEARTBEAT_SECONDS)

    async def beat(self) -> None:
        if self.current is None:
            self.engine_ready = (await self.engine.check()).ready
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

    def resume(self) -> None:
        """The Helper fixed the problem, or wants to try again now."""
        self.pause = None

    # --- Choosing work --------------------------------------------------------------------

    async def run_next(self) -> bool:
        """Handle one request. ``False`` means there was nothing to do."""
        if self.pause and self.clock() >= self.pause.until:
            self.pause = None
        for request in self.exchange.requests():
            if self._handle_repackage(request):
                return True
            status = self.exchange.read_status(request.request_id)
            if status and status.state in FINISHED_STATES:
                continue
            if self.exchange.acknowledgement(request.request_id):
                continue
            if self.exchange.is_cancelled(request.request_id):
                self._finish(request, "cancelled", "This search was cancelled.")
                return True
            if self.pause or not self.accepting or not self.config.automatic:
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
        resuming = (self.folders.work / request.request_id / "state.json").is_file()
        if request.request_id in started or resuming:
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
        checkpoint = Checkpoint.open(self.folders.work, request, self.clock())
        cancel = CancelToken(lambda: self.exchange.is_cancelled(request.request_id))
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
            with stay_awake():
                await self._run_stages(context, plan)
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
        except OSError:
            # Disk or shared-folder trouble. Keep the checkpoint and try again later.
            context.checkpoint.state.elapsed_seconds = context.elapsed_seconds
            raise
        except Exception as error:
            log_event("request_failed", request_id=request.request_id, error=error)
            self._finish(
                request, "failed", "This search didn't finish.", code="unexpected", context=context
            )
        finally:
            self.current = None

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
        self.exchange.write_status(
            StatusFile(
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
        )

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
                message="Your search is saved. It will continue soon.",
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
        log_event("request_finished", request_id=request.request_id, state=state)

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

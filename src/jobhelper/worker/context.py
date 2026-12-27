"""What every stage can use: the request, saved work, AI calls, limits and progress."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from jobhelper.shared.config import WorkerConfig
from jobhelper.shared.engines.base import (
    PAUSING_ERRORS,
    AIEngine,
    AITask,
    CancelToken,
    EngineError,
    run_validated,
)
from jobhelper.shared.engines.prompts import render
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import BatchPayload, ProgressCounts, RequestEnvelope, utc_now
from jobhelper.shared.schemas import strict_schema
from jobhelper.worker.checkpoint import Checkpoint, LimitKind

RATE_LIMIT_WAITS = (30.0, 60.0, 120.0)
# Finding jobs may use this share of the whole time, so that there is always time to write resumes.
FINDING_SHARE = 0.65
# Shares of the time for finding jobs: searching, and then checking pages. The rest is for scores.
SEARCH_SHARE = 0.5
VERIFY_SHARE = 0.65


class LimitReachedError(Exception):
    """A batch limit from Section 11.10 was reached. Finished work is still returned."""

    def __init__(self, kind: LimitKind) -> None:
        super().__init__(kind)
        self.kind: LimitKind = kind


@dataclass
class ExtraRound:
    """One more round of searching. Its own limits end only this round, never the whole batch."""

    payload: BatchPayload
    earlier: list[Checkpoint]
    starts_at: float  # Seconds of working time.
    keep_calls: int  # AI calls that the rest of the batch still needs.
    counts_before: ProgressCounts
    is_over: bool = False


@dataclass
class Context:
    request: RequestEnvelope
    config: WorkerConfig
    engine: AIEngine
    checkpoint: Checkpoint
    cancel: CancelToken
    report: Callable[[], None] = lambda: None
    clock: Callable[[], datetime] = utc_now
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    services: Any = None
    extra: ExtraRound | None = None
    _resumed_at: float = field(init=False)
    _elapsed_before: float = field(init=False)

    def __post_init__(self) -> None:
        self._resumed_at = self.monotonic()
        self._elapsed_before = self.checkpoint.state.elapsed_seconds

    # --- Limits ---

    @property
    def elapsed_seconds(self) -> float:
        """Working time only. Time while the laptop was off does not count."""
        return self._elapsed_before + self.monotonic() - self._resumed_at

    @property
    def seconds_left(self) -> float:
        if self.extra:
            return self.seconds_until(1)
        return self.config.limits.batch_minutes * 60 - self.elapsed_seconds

    def seconds_until(self, share: float) -> float:
        """Time left before this share of the time for finding jobs is used."""
        start = self.extra.starts_at if self.extra else 0
        end = self.config.limits.batch_minutes * 60 * FINDING_SHARE
        return start + max(end - start, 0) * share - self.elapsed_seconds

    @property
    def calls_left(self) -> int:
        kept = self.extra.keep_calls if self.extra else 0
        return max(self.config.limits.ai_calls - self.checkpoint.state.ai_calls - kept, 0)

    @property
    def ai_allowed(self) -> bool:
        if self.extra and self.extra.is_over:
            return False
        return self.checkpoint.state.limit_reached is None

    def check_time(self) -> None:
        if self.seconds_left <= 0:
            raise LimitReachedError("time")

    def _before_call(self) -> float:
        self.check_time()
        if self.calls_left <= 0:
            raise LimitReachedError("ai_calls")
        self.checkpoint.state.ai_calls += 1
        self.save()
        return min(self.seconds_left, self.config.limits.ai_call_minutes * 60)

    def limit_reached(self, error: LimitReachedError) -> None:
        """Remember the limit, so later stages finish without AI."""
        if self.extra:
            self.extra.is_over = True
        elif self.checkpoint.state.limit_reached is None:
            self.checkpoint.state.limit_reached = error.kind
            self.mark_incomplete(
                "The search reached its time limit."
                if error.kind == "time"
                else "The search reached its limit for AI use."
            )
            log_event("batch_limit_reached", kind=error.kind)

    # --- Progress ---

    def save(self) -> None:
        self.checkpoint.state.elapsed_seconds = self.elapsed_seconds
        self.checkpoint.save_state(self.clock())

    def warn(self, message: str) -> None:
        """Add a warning in plain English. Dad reads these.

        One more round is a bonus, so what it could not do is no warning about the search.
        """
        if self.extra is None and message not in self.checkpoint.state.warnings:
            self.checkpoint.state.warnings.append(message)
        self.save()

    def mark_incomplete(self, message: str) -> None:
        """The result is usable, but part of the search did not finish."""
        if self.extra is None:
            self.checkpoint.state.incomplete = True
        self.warn(message)

    def count(self, **counts: int) -> None:
        """What this round has so far. Dad sees it together with the rounds before it."""
        state = self.checkpoint.state
        if self.extra:
            before = self.extra.counts_before
            counts = {name: number + getattr(before, name) for name, number in counts.items()}
        state.counts = state.counts.model_copy(update=counts)
        self.save()
        self.report()

    def count_found(self, more: int) -> None:
        state = self.checkpoint.state
        state.counts = state.counts.model_copy(update={"found": state.counts.found + more})
        self.save()
        self.report()

    # --- AI ---

    async def ask[ModelT: BaseModel](
        self, task: str, model: type[ModelT], *, allow_web: bool = False, **data: Any
    ) -> ModelT:
        """Ask the AI once. The same question after a restart uses the saved answer."""
        self.cancel.raise_if_cancelled()
        prompt = render(task, **data)
        saved = self.checkpoint.saved_answer(task, prompt)
        if saved is not None:
            try:
                return model.model_validate(saved)
            except ValidationError:
                log_event("saved_answer_ignored", task=task)
        ai_task = AITask(
            name=task,
            prompt=prompt,
            output_schema=strict_schema(model),
            allow_web=allow_web,
            timeout_seconds=self.config.limits.ai_call_minutes * 60,
        )
        for wait in (*RATE_LIMIT_WAITS, None):
            try:
                answer = await run_validated(
                    self.engine, ai_task, model, self.cancel, before_call=self._before_call
                )
            except EngineError as error:
                log_event("ai_call_failed", task=task, code=error.code)
                # A call cut short by the batch time limit is the limit, not a slow answer.
                if error.code == "timeout":
                    self.check_time()
                if error.code != "rate_limited" or wait is None:
                    raise
                await self._wait(wait)
            else:
                self.checkpoint.save_answer(task, prompt, answer.model_dump(mode="json"))
                return answer
        raise AssertionError("unreachable")

    async def _wait(self, seconds: float) -> None:
        self.check_time()
        self.cancel.raise_if_cancelled()
        await self.sleep(min(seconds, max(self.seconds_left, 0)))
        self.cancel.raise_if_cancelled()


async def run_all(
    context: Context, jobs: Sequence[Coroutine[Any, Any, None]], *, at_once: int, share: float
) -> bool:
    """Run source checks together. ``False`` means that time ran out before all had finished.

    Each job must store its own results as it goes, so finished work survives either way.
    """
    gate = asyncio.Semaphore(at_once)

    async def guarded(job: Coroutine[Any, Any, None]) -> None:
        async with gate:
            await job

    tasks = [asyncio.ensure_future(guarded(job)) for job in jobs]
    watcher = asyncio.ensure_future(context.cancel.wait())
    try:
        waiting = set(tasks)
        while waiting:
            context.cancel.raise_if_cancelled()
            left = context.seconds_until(share)
            if left <= 0:
                return False
            done, _ = await asyncio.wait(
                {*waiting, watcher}, timeout=left, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done & waiting:
                task.result()  # Raises an unexpected error instead of hiding it.
            waiting -= done
        return True
    finally:
        for task in (*tasks, watcher):
            task.cancel()
        await asyncio.gather(*tasks, watcher, return_exceptions=True)
        for job in jobs:
            job.close()  # Does nothing for finished jobs. Python warns about unstarted ones.


def raise_unless_recoverable(error: EngineError) -> None:
    """Stages may use a fallback for one bad answer, but not when the engine must pause."""
    if error.code in PAUSING_ERRORS or error.code in {"cancelled", "rate_limited"}:
        raise error

"""The swappable AI interface (SPEC.md Section 12.1)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

EngineErrorCode = Literal[
    "not_signed_in",
    "not_installed",
    "rate_limited",
    "usage_exhausted",
    "blocked_by_admin",
    "timeout",
    "invalid_output",
    "network",
    "cancelled",
    "unknown",
]

# With these, more calls cannot succeed until a person does something or time passes.
PAUSING_ERRORS: frozenset[str] = frozenset(
    {"not_signed_in", "not_installed", "usage_exhausted", "blocked_by_admin"}
)


class EngineError(Exception):
    """An AI call failed. ``detail`` must never contain prompt or answer text."""

    def __init__(
        self, code: EngineErrorCode, detail: str = "", retry_at: datetime | None = None
    ) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code: EngineErrorCode = code
        self.detail = detail
        self.retry_at = retry_at


class CancelToken:
    """Can be cancelled directly, or by an outside signal such as a cancel file."""

    def __init__(self, check: Callable[[], bool] | None = None) -> None:
        self._cancelled = False
        self._check = check

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        if not self._cancelled and self._check is not None and self._check():
            self._cancelled = True
        return self._cancelled

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise EngineError("cancelled")

    async def wait(self, poll_seconds: float = 0.25) -> None:
        while not self.cancelled:
            await asyncio.sleep(poll_seconds)


class AITask(BaseModel):
    name: str
    prompt: str
    output_schema: dict[str, Any]
    allow_web: bool = False
    timeout_seconds: float = 600


class AIResult(BaseModel):
    data: dict[str, Any]
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    search_count: int | None = None


class EngineHealth(BaseModel):
    ready: bool
    code: EngineErrorCode | None = None
    detail: str = ""


class ChatImage(BaseModel):
    mime_type: Literal["image/png", "image/jpeg", "image/webp"]
    data: bytes


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    system: str
    turns: list[ChatTurn]
    image: ChatImage | None = None
    max_output_tokens: int = 2048


class ChatEvent(BaseModel):
    """Text pieces, then one ``done`` event with the usage if the provider reports it."""

    kind: Literal["text", "done"]
    text: str = ""
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class AIEngine(Protocol):
    name: str

    async def check(self) -> EngineHealth: ...
    async def run(self, task: AITask, cancel: CancelToken) -> AIResult: ...


class ChatEngine(Protocol):
    def stream(self, request: ChatRequest, cancel: CancelToken) -> AsyncIterator[ChatEvent]: ...


async def run_with_limits(
    engine: AIEngine, task: AITask, cancel: CancelToken, timeout_seconds: float | None = None
) -> AIResult:
    """Run one call and stop it on timeout or cancellation, whichever comes first."""
    cancel.raise_if_cancelled()
    limit = min(task.timeout_seconds, timeout_seconds or task.timeout_seconds)
    call = asyncio.ensure_future(engine.run(task, cancel))
    watcher = asyncio.ensure_future(cancel.wait())
    try:
        done, _ = await asyncio.wait(
            {call, watcher}, timeout=limit, return_when=asyncio.FIRST_COMPLETED
        )
        if call in done:
            return call.result()
        raise EngineError("cancelled" if watcher in done else "timeout")
    finally:
        for task_ in (call, watcher):
            task_.cancel()
        await asyncio.gather(call, watcher, return_exceptions=True)


def _problems(error: ValidationError) -> str:
    """Where the answer was wrong, without repeating the answer itself."""
    lines = []
    for item in error.errors(include_input=False, include_url=False, include_context=False)[:20]:
        place = ".".join(str(part) for part in item["loc"]) or "(whole answer)"
        lines.append(f"- {place}: {item['msg']}")
    return "\n".join(lines)


async def run_validated[ModelT: BaseModel](
    engine: AIEngine,
    task: AITask,
    model: type[ModelT],
    cancel: CancelToken,
    *,
    before_call: Callable[[], float | None] = lambda: None,
) -> ModelT:
    """Get a valid answer, retrying an invalid one once with the validation errors.

    ``before_call`` runs before every call, retries included. It can refuse the call by
    raising, or return the seconds that are left.
    """
    prompt = task.prompt
    for attempt in (1, 2):
        cancel.raise_if_cancelled()
        seconds = before_call()
        attempt_task = task.model_copy(update={"prompt": prompt})
        result = await run_with_limits(engine, attempt_task, cancel, seconds)
        try:
            return model.model_validate(result.data)
        except ValidationError as error:
            if attempt == 2:
                raise EngineError("invalid_output", f"{error.error_count()} problems") from None
            prompt = (
                f"{task.prompt}\n\nYour previous answer did not match the required structure:\n"
                f"{_problems(error)}\nReturn a complete corrected answer."
            )
    raise AssertionError("unreachable")

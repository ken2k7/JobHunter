"""Connects Dad's own Claude plan with one button, on a laptop that also does the searching.

Claude Code comes from Anthropic and is installed by Anthropic's installer. The sign-in happens on
Anthropic's page and stays with Claude Code: this app never sees a password, a code or a token.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import aclosing
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

from jobhelper.app.services.settings import Settings
from jobhelper.shared.engines.base import (
    AIEngine,
    AIResult,
    AITask,
    CancelToken,
    ChatEngine,
    ChatEvent,
    ChatRequest,
    EngineError,
    EngineErrorCode,
    EngineHealth,
    run_with_limits,
)
from jobhelper.shared.engines.claude import ClaudeChat, ClaudeCode, ClaudeEngine
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now, utc_text

LOOK_SECONDS = 30.0
CHECK_AGAIN_AFTER = timedelta(minutes=10)
UPDATE_AFTER = timedelta(days=7)
INSTALL_SECONDS = 30 * 60  # A few hundred megabytes, also over a slow connection.
SIGN_IN_SECONDS = 15 * 60  # Dad may have to look for his password first.
TRY_SECONDS = 3 * 60
UPDATE_SECONDS = 30 * 60
GOES_ON_SOON = timedelta(minutes=2)  # The worker needs a moment after a new sign-in.

ClaudeState = Literal[
    "checking", "not_connected", "installing", "signing_in", "testing", "connected"
]
ClaudeProblem = Literal[
    "not_signed_in",  # It worked before, but Claude wants a new sign-in.
    "install_failed",
    "sign_in_failed",
    "no_plan",  # Signed in, but this account may not use Claude Code.
    "network",
    "other",
]
_WORKING: frozenset[ClaudeState] = frozenset({"installing", "signing_in", "testing"})
_SIGN_IN_AGAIN = frozenset({"not_signed_in", "not_installed", "blocked_by_admin"})
# Claude Code says that it is signed in, but something else is wrong. Only a new try can help.
_DOUBTFUL: frozenset[ClaudeProblem] = frozenset({"not_signed_in", "no_plan", "other"})
_ANSWER = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


class ClaudeInfo(BaseModel):
    state: ClaudeState
    problem: ClaudeProblem | None = None


class _FailedError(Exception):
    def __init__(self, problem: ClaudeProblem) -> None:
        super().__init__(problem)
        self.problem = problem


class ClaudeAccount:
    def __init__(
        self,
        program: ClaudeCode,
        settings: Settings,
        *,
        changed: Callable[[], None],
        connected: Callable[[], None],
        paused_because: Callable[[], str | None],
        is_searching: Callable[[], bool],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._program = program
        self._settings = settings
        self._changed = changed
        self._connected = connected
        self._paused_because = paused_because
        self._is_searching = is_searching
        self._clock = clock
        self._lock = threading.Lock()
        self._info = ClaudeInfo(state="checking")
        self._checked_at: datetime | None = None
        self._connected_at: datetime | None = None
        self._is_doubtful = False
        self._cancel = CancelToken()  # Of the newest attempt. It replaces the one before.
        self._thread: threading.Thread | None = None

    # --- What the interface shows ---------------------------------------------------------

    def info(self) -> ClaudeInfo:
        info, since = self._info, self._connected_at
        if info.state != "connected" or (since and self._clock() - since < GOES_ON_SOON):
            return info
        # Claude Code can think that it is signed in until it really asks for something.
        reason = self._paused_because()
        if reason in _SIGN_IN_AGAIN:
            problem: ClaudeProblem = "no_plan" if reason == "blocked_by_admin" else "not_signed_in"
            return ClaudeInfo(state="not_connected", problem=problem)
        return info

    def is_connected(self) -> bool:
        return self.info().state == "connected"

    def chat(self) -> ChatEngine | None:
        return _Chat(ClaudeChat(self._program), self._lost) if self.is_connected() else None

    def writer(self) -> AIEngine | None:
        """Changes resumes and letters with the same sign-in."""
        return _Writer(ClaudeEngine(self._program), self._lost) if self.is_connected() else None

    def _set(
        self, cancel: CancelToken, state: ClaudeState, problem: ClaudeProblem | None = None
    ) -> None:
        with self._lock:
            info = ClaudeInfo(state=state, problem=problem)
            if cancel is not self._cancel or cancel.cancelled or info == self._info:
                return
            self._info = info
        log_event("claude_state", state=state, code=problem)
        self._changed()

    def _lost(self) -> None:
        """The chat found out that the sign-in has ended."""
        if self._info.state not in _WORKING:
            self._is_doubtful = True
            self._set(self._cancel, "not_connected", "not_signed_in")

    # --- In the background ----------------------------------------------------------------

    def look(self) -> None:
        """Often while something is missing, because Dad can also sign in somewhere else."""
        cancel, now = self._cancel, self._clock()
        info = self._info
        if info.state in _WORKING:
            return
        is_new = self._checked_at is not None and now - self._checked_at < CHECK_AGAIN_AFTER
        if info.state != "connected" or not is_new:
            health = asyncio.run(self._program.check())
            self._checked_at = now
            if health.ready:
                if not self._is_doubtful:
                    self._set(cancel, "connected")
            elif health.code != "timeout":
                again: ClaudeProblem | None = (
                    "not_signed_in" if info.state == "connected" else info.problem
                )
                self._set(cancel, "not_connected", again)
        if self._info.state == "connected" and not self._is_searching():
            self._update_sometimes(now)

    def _update_sometimes(self, now: datetime) -> None:
        saved = self._settings.read().claude_updated_at
        if saved and now - datetime.fromisoformat(saved) < UPDATE_AFTER:
            return
        self._settings.write(claude_updated_at=utc_text(now))  # Also when it fails now.
        if saved:  # It was installed a moment ago the first time.
            try:
                asyncio.run(self._limited(self._program.update(), CancelToken(), UPDATE_SECONDS))
            except EngineError as error:
                log_event("claude_not_updated", code=error.code)

    # --- Connecting -----------------------------------------------------------------------

    def connect(self) -> ClaudeInfo:
        """Install, sign in and try it. Pressing the button again starts the sign-in anew."""
        with self._lock:
            now = self.info()
            must_sign_in = now.state == "signing_in" or now.problem in ("not_signed_in", "no_plan")
            self._cancel.cancel()
            self._cancel = cancel = CancelToken()
            before, self._info = self._thread, ClaudeInfo(state="testing")
            self._thread = threading.Thread(
                target=self._connect, args=(cancel, must_sign_in, before), daemon=True
            )
        self._changed()
        self._thread.start()
        return self._info

    def close(self) -> None:
        """Dad closes the app. An open sign-in must not stay behind."""
        self._cancel.cancel()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(10)

    def _connect(
        self, cancel: CancelToken, must_sign_in: bool, before: threading.Thread | None
    ) -> None:
        if before is not None:
            before.join(30)
        try:
            asyncio.run(self._steps(cancel, must_sign_in))
        except _FailedError as error:
            self._is_doubtful = error.problem in _DOUBTFUL
            self._set(cancel, "not_connected", error.problem)
        except EngineError as error:
            if error.code != "cancelled":
                self._set(
                    cancel, "not_connected", "network" if error.code == "network" else "other"
                )
        except Exception as error:
            log_event("claude_not_connected", error=error)
            self._set(cancel, "not_connected", "other")
        else:
            self._checked_at = self._connected_at = self._clock()
            self._is_doubtful = False
            self._set(cancel, "connected")
            self._connected()

    async def _steps(self, cancel: CancelToken, must_sign_in: bool) -> None:
        health = await self._program.check()
        if health.code == "not_installed":
            self._set(cancel, "installing")
            if not await self._limited(self._program.install(), cancel, INSTALL_SECONDS):
                raise _FailedError("install_failed")
            health = await self._program.check()
        if must_sign_in or not health.ready:
            await self._sign_in(cancel)
            await self._try(cancel)
            return
        try:
            await self._try(cancel)
        except _FailedError:  # An old sign-in that has ended, or an account without a plan.
            await self._sign_in(cancel)
            await self._try(cancel)

    async def _sign_in(self, cancel: CancelToken) -> None:
        self._set(cancel, "signing_in")
        try:
            done = await self._limited(self._program.sign_in(), cancel, SIGN_IN_SECONDS)
        except EngineError as error:
            if error.code != "timeout":
                raise
            done = False
        if not done:
            raise _FailedError("sign_in_failed")

    async def _try(self, cancel: CancelToken) -> None:
        """One tiny question, so that Dad learns about a problem now and not in his first search."""
        self._set(cancel, "testing")
        code = await self._ask(cancel)
        if code == "not_installed":  # This version is too old, or damaged.
            await self._limited(self._program.update(), cancel, UPDATE_SECONDS)
            code = await self._ask(cancel)
        if code in (None, "usage_exhausted", "rate_limited", "invalid_output"):
            return  # Claude answers, or only has no time now.
        if code == "network":
            raise _FailedError("network")
        if code == "blocked_by_admin" or not (await self._program.status()).get("subscriptionType"):
            raise _FailedError("no_plan")
        raise _FailedError("not_signed_in" if code == "not_signed_in" else "other")

    async def _ask(self, cancel: CancelToken) -> EngineErrorCode | None:
        task = AITask(
            name="try_claude",
            prompt="This is a connection test. Answer with ok set to true.",
            output_schema=_ANSWER,
            timeout_seconds=TRY_SECONDS,
        )
        try:
            await run_with_limits(ClaudeEngine(self._program), task, cancel)
        except EngineError as error:
            if error.code == "cancelled":
                raise
            return error.code
        return None

    @staticmethod
    async def _limited[T](work: Coroutine[Any, Any, T], cancel: CancelToken, seconds: float) -> T:
        """Stop the program when Dad starts again, closes the app, or never comes back."""
        job = asyncio.ensure_future(work)
        watcher = asyncio.ensure_future(cancel.wait())
        waited_for: list[asyncio.Future[Any]] = [job, watcher]
        try:
            await asyncio.wait(waited_for, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            if job.done():
                return job.result()
            raise EngineError("cancelled" if watcher.done() else "timeout")
        finally:
            job.cancel()
            watcher.cancel()
            await asyncio.gather(*waited_for, return_exceptions=True)


class _Chat:
    """The chat, which also notices when Claude wants a new sign-in."""

    def __init__(self, chat: ClaudeChat, lost: Callable[[], None]) -> None:
        self._chat = chat
        self._lost = lost

    async def stream(self, request: ChatRequest, cancel: CancelToken) -> AsyncIterator[ChatEvent]:
        try:
            async with aclosing(self._chat.stream(request, cancel)) as events:  # type: ignore[type-var]
                async for event in events:
                    yield event
        except EngineError as error:
            if error.code in _SIGN_IN_AGAIN:
                self._lost()
            raise


class _Writer:
    """Like the chat: it says when Claude wants a new sign-in."""

    name = "claude"

    def __init__(self, engine: ClaudeEngine, lost: Callable[[], None]) -> None:
        self._engine = engine
        self._lost = lost

    async def check(self) -> EngineHealth:
        return await self._engine.check()

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        try:
            return await self._engine.run(task, cancel)
        except EngineError as error:
            if error.code in _SIGN_IN_AGAIN:
                self._lost()
            raise

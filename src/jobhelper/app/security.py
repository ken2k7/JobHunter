"""Only this app's own window may talk to the server (SPEC.md Section 19.3)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from jobhelper.app.errors import ErrorDetail, error_response
from jobhelper.shared.logging import log_event

HOST = "127.0.0.1"
MAX_BODY_BYTES = 15_000_000
OPEN_PATHS = frozenset({"/api/health"})


def new_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits.


@dataclass(frozen=True)
class Access:
    """What a request must carry. ``other_tokens`` each open one path and nothing else."""

    port: int
    token: str = field(default_factory=new_token, repr=False)
    other_tokens: dict[str, str] = field(default_factory=dict, repr=False)
    style_nonce: str = field(default_factory=new_token)  # For the styles that dialogs add.

    @property
    def host(self) -> str:
        return f"{HOST}:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}"


def content_security_policy(style_nonce: str) -> str:
    return "; ".join(
        [
            "default-src 'none'",
            "script-src 'self'",
            f"style-src 'self' 'nonce-{style_nonce}'",
            "img-src 'self' data: blob:",
            "font-src 'self'",
            "connect-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        ]
    )


_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
}


class SecurityMiddleware:
    """Runs before everything else, so a new route is protected without doing anything."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app = app
        self.access = access
        policy = content_security_policy(access.style_nonce)
        self._headers = _HEADERS | {"Content-Security-Policy": policy}

    def _problem(self, path: str, headers: Headers) -> tuple[int, str, str] | None:
        # A website can point its own name at 127.0.0.1. The Host header shows that name.
        if headers.getlist("host") != [self.access.host]:
            return 400, "wrong_host", "This address isn't allowed."
        origins = headers.getlist("origin")
        if origins and origins != [self.access.origin]:
            return 403, "wrong_origin", "This page isn't allowed to use Job Helper."
        if not (path == "/api" or path.startswith("/api/")) or path in OPEN_PATHS:
            return None  # The interface files hold nothing private.
        expected = self.access.other_tokens.get(path, self.access.token)
        kind, _, given = headers.get("authorization", "").partition(" ")
        if kind != "Bearer" or not secrets.compare_digest(given.encode(), expected.encode()):
            return 401, "not_signed_in", "Please close Job Helper and open it again."
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return  # There are no WebSockets here.
        path, headers = scope["path"], Headers(scope=scope)
        received = 0

        async def send_safely(message: Message) -> None:
            if message["type"] == "http.response.start":
                answer = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    answer[name] = value
                answer.setdefault("Cache-Control", "no-store")
            await send(message)

        async def refuse(status: int, code: str, message: str) -> None:
            log_event("request_refused", code=code)
            detail = ErrorDetail(code=code, message=message, retryable=False)
            await error_response(status, detail)(scope, receive, send_safely)

        if problem := self._problem(path, headers):
            await refuse(*problem)
            return

        started = too_large = False

        async def receive_limited() -> Message:
            nonlocal received, too_large
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES and not too_large:
                too_large = True
                log_event("request_too_large")
            # Reading ends here, as if the window had been closed.
            return {"type": "http.disconnect"} if too_large else message

        async def send_unless_too_large(message: Message) -> None:
            nonlocal started
            if started or not too_large:
                started = True
                await send_safely(message)

        try:
            await self.app(scope, receive_limited, send_unless_too_large)
        finally:
            if too_large and not started:
                await refuse(413, "too_large", "This file is too large.")

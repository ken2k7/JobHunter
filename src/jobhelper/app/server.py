"""The local server: routes, interface files, and running it on a free port."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import ASGIApp

from jobhelper import __version__
from jobhelper.app.errors import ErrorBody, add_error_handlers
from jobhelper.app.instance import OPEN_PATH
from jobhelper.app.routes import (
    batches,
    chats,
    data,
    excel,
    files,
    instance,
    jobs,
    profile,
    requests,
    search,
    session,
    settings,
)
from jobhelper.app.security import HOST, Access, SecurityMiddleware, new_token
from jobhelper.app.state import AppState
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import resource_folder

_NOT_BUILT = """<!doctype html><title>Job Helper</title>
<p>The interface has not been built yet. Run: npm --prefix ui run build</p>"""


def create_app(
    state: AppState | None = None, interface: Path | None = None, style_nonce: str = ""
) -> FastAPI:
    """All routes, without the access checks. ``protect`` adds those."""
    app = FastAPI(
        title="Job Helper",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        generate_unique_id_function=lambda route: route.name,
        responses={"default": {"model": ErrorBody}},
    )
    app.state.jobhelper = state
    add_error_handlers(app)
    for routes in (
        session,
        settings,
        profile,
        search,
        requests,
        batches,
        jobs,
        files,
        excel,
        chats,
        data,
        instance,
    ):
        app.include_router(routes.router, prefix="/api")
    _add_interface(app, interface or resource_folder("ui") / "dist", style_nonce)
    return app


def _add_interface(app: FastAPI, folder: Path, style_nonce: str) -> None:
    # The list is made once. A path from a request is only ever looked up in it.
    files = {
        f"/{path.relative_to(folder).as_posix()}": path
        for path in (folder.rglob("*") if folder.is_dir() else ())
        if path.is_file()
    }

    @app.get("/{path:path}", include_in_schema=False)
    def interface(path: str) -> Response:
        address = f"/{path}"
        if address == "/api" or address.startswith("/api/"):
            raise HTTPException(404)
        if address == "/index.html":
            address = "/"
        if found := files.get(address):
            return FileResponse(found)
        if "." in address.rsplit("/", 1)[-1]:
            raise HTTPException(404)
        # Every other address is a screen, so links to a job keep working.
        index = files.get("/index.html")
        if index is None:
            return HTMLResponse(_NOT_BUILT, status_code=503)
        page = index.read_text(encoding="utf-8")
        return HTMLResponse(page.replace("__STYLE_NONCE__", style_nonce))


def protect(app: ASGIApp, access: Access) -> ASGIApp:
    return SecurityMiddleware(app, access)


class LocalServer:
    """Runs in its own thread, because the window needs the main one."""

    def __init__(self, state: AppState, interface: Path | None = None) -> None:
        self.state = state
        # Bind first, so the port is known before the first request is checked.
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind((HOST, 0))
        self.instance_token = new_token()
        self.access = Access(
            port=self._socket.getsockname()[1], other_tokens={OPEN_PATH: self.instance_token}
        )
        self._server = uvicorn.Server(
            uvicorn.Config(
                protect(create_app(state, interface, self.access.style_nonce), self.access),
                log_config=None,
                access_log=False,
                server_header=False,
                proxy_headers=False,
                ws="none",
                timeout_graceful_shutdown=2,
            )
        )
        self._thread = threading.Thread(target=self._run, name="server", daemon=True)
        state.address = self.address

    def _run(self) -> None:
        self._server.run(sockets=[self._socket])

    def address(self, path: str = "/") -> str:
        """A screen of the app. The token is after "#", which browsers never send or log."""
        return f"{self.access.origin}{path}#token={self.access.token}"

    def start(self, seconds: float = 15) -> None:
        self._thread.start()
        limit = time.monotonic() + seconds
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > limit:
                raise RuntimeError("The local server did not start")
            time.sleep(0.01)
        log_event("server_started")

    def stop(self) -> None:
        self.state.events.close()
        self.state.chats.stop_all()
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._socket.close()
        log_event("server_stopped")

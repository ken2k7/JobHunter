"""The shared folder, and whether the Helper's laptop answers (SPEC.md Sections 8.5 and 17.3)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.errors import ApiError
from jobhelper.app.services.settings import Settings
from jobhelper.shared.exchange import AppExchange, ExchangeError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now

HelperState = Literal[
    "not_connected",  # No folder was chosen yet.
    "folder_missing",
    "update_needed",
    "off",
    "needs_help",  # The laptop is on, but a person must fix something there.
    "resting",  # The AI has no time now. Work goes on by itself.
    "working",
    "ready",
]


class ConnectionInfo(BaseModel):
    state: HelperState
    folder: str | None
    folder_works: bool
    folder_known: bool  # ``False`` until the Helper's laptop has used this folder.
    can_change: bool


class Connection:
    def __init__(
        self,
        settings: Settings,
        clock: Callable[[], datetime] = utc_now,
        own_folder: Path | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._own_folder = own_folder  # Never saved, so Dad's real choice stays as it was.
        self._exchange: AppExchange | None = None
        #: The error code of work that waits. ``Requests`` knows it.
        self.paused_because: Callable[[], str | None] = lambda: None

    @property
    def folder(self) -> Path | None:
        if self._own_folder is not None:
            return self._own_folder
        saved = self._settings.read().exchange_folder
        return Path(saved) if saved else None

    def exchange(self) -> AppExchange | None:
        folder = self.folder
        if folder is None:
            return None
        if self._exchange is None or self._exchange.root != folder:
            self._exchange = AppExchange(folder, clock=self._clock)
        return self._exchange

    def require(self) -> AppExchange:
        """The folder, ready for writing. Otherwise an error that Dad can understand."""
        exchange = self.exchange()
        if exchange is None:
            raise ApiError("not_connected", "Connect the shared folder first.", status=409)
        exchange.check_protocol()
        return exchange

    def state(self) -> HelperState:
        exchange = self.exchange()
        if exchange is None:
            return "not_connected"
        try:
            exchange.check_protocol()
        except ExchangeError as error:
            return "update_needed" if error.code == "update_needed" else "folder_missing"
        beat = exchange.heartbeat()
        if beat is None or not exchange.worker_online():
            return "off"
        if beat.state == "paused" or not beat.engine_ready:
            reason = self.paused_because()
            return "resting" if reason in ("usage_exhausted", "rate_limited") else "needs_help"
        return "working" if beat.state == "running" else "ready"

    def info(self) -> ConnectionInfo:
        folder = self.folder
        return ConnectionInfo(
            state=self.state(),
            folder=str(folder) if folder else None,
            folder_works=folder is not None and can_write(folder),
            folder_known=folder is not None and (folder / "protocol.json").is_file(),
            can_change=self._own_folder is None,
        )

    def choose(self, folder: Path) -> ConnectionInfo:
        """Only for a folder that a person picked in a Windows dialog on this laptop."""
        if self._own_folder is not None:
            raise ApiError("not_available", "This laptop also does the searching.", status=409)
        if not can_write(folder):
            raise ApiError("folder_not_writable", "Job Helper can't save files in this folder.")
        self._settings.write(exchange_folder=str(folder))
        log_event("exchange_folder_changed")
        return self.info()


def can_write(folder: Path) -> bool:
    """Write and delete a small hidden file, because a visible folder may still be read-only."""
    test = folder / f".{uuid.uuid4().hex}.tmp"
    try:
        test.write_bytes(b"test")
        test.unlink()
    except OSError:
        return False
    return True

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
    "working",
    "ready",
]


class ConnectionInfo(BaseModel):
    state: HelperState
    folder: str | None
    folder_works: bool


class Connection:
    def __init__(self, settings: Settings, clock: Callable[[], datetime] = utc_now) -> None:
        self._settings = settings
        self._clock = clock
        self._exchange: AppExchange | None = None

    def exchange(self) -> AppExchange | None:
        folder = self._settings.read().exchange_folder
        if not folder:
            return None
        if self._exchange is None or self._exchange.root != Path(folder):
            self._exchange = AppExchange(Path(folder), clock=self._clock)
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
            return "needs_help"
        return "working" if beat.state == "running" else "ready"

    def info(self) -> ConnectionInfo:
        folder = self._settings.read().exchange_folder
        works = bool(folder) and can_write(Path(folder))
        return ConnectionInfo(state=self.state(), folder=folder or None, folder_works=works)

    def choose(self, folder: Path) -> ConnectionInfo:
        """Only for a folder that a person picked in a Windows dialog on this laptop."""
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

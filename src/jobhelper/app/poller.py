"""Looks at the shared folder in the background, because synced drives send no signals."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import timedelta

from jobhelper.app.state import AppState
from jobhelper.shared.exchange import POLL_SECONDS
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now

LOCAL_POLL_SECONDS = 0.5  # A folder on this laptop costs nothing to check.
CLEAN_UP_EVERY = timedelta(hours=12)


class Repeater:
    """Does one thing again and again on a thread of its own."""

    def __init__(self, name: str, seconds: float, look: Callable[[], None]) -> None:
        self._name = name
        self._seconds = seconds
        self._look = look
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._look()
            except Exception as error:  # One bad moment must not end all later ones.
                log_event("poll_failed", task=self._name, error=error)
            self._stop.wait(self._seconds)


class Poller(Repeater):
    def __init__(self, state: AppState, seconds: float | None = None) -> None:
        local = state.own_exchange is not None
        super().__init__(
            "poller", seconds or (LOCAL_POLL_SECONDS if local else POLL_SECONDS), self.look
        )
        self._state = state
        self._seen: tuple[object, ...] | None = None
        self._next_clean_up = utc_now()

    def look(self) -> None:
        self._state.files.look()
        self._state.requests.poll()
        claude = self._state.claude
        seen = (
            self._state.connection.state(),
            self._state.space_needed_mb() > 0,
            claude.info().state if claude else None,
        )
        if seen != self._seen:
            self._seen = seen
            self._state.events.publish("session")
            self._state.events.publish("settings")
        exchange = self._state.connection.exchange()
        if exchange is not None and utc_now() >= self._next_clean_up:
            self._next_clean_up = utc_now() + CLEAN_UP_EVERY
            exchange.clean_up()

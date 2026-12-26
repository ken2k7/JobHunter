"""Looks at the shared folder in the background, because synced drives send no signals."""

from __future__ import annotations

import threading
from datetime import timedelta

from jobhelper.app.state import AppState
from jobhelper.shared.exchange import POLL_SECONDS
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now

LOCAL_POLL_SECONDS = 0.5  # A folder on this laptop costs nothing to check.
CLEAN_UP_EVERY = timedelta(hours=12)


class Poller:
    def __init__(self, state: AppState, seconds: float | None = None) -> None:
        local = state.own_exchange is not None
        self._seconds = seconds or (LOCAL_POLL_SECONDS if local else POLL_SECONDS)
        self._state = state
        self._stop = threading.Event()
        self._helper: str | None = None
        self._next_clean_up = utc_now()
        self._thread = threading.Thread(target=self._run, name="poller", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.look()
            except Exception as error:  # One bad moment must not end all later ones.
                log_event("poll_failed", error=error)
            self._stop.wait(self._seconds)

    def look(self) -> None:
        self._state.files.look()
        self._state.requests.poll()
        helper = self._state.connection.state()
        if helper != self._helper:
            self._helper = helper
            self._state.events.publish("session")
            self._state.events.publish("settings")
        exchange = self._state.connection.exchange()
        if exchange is not None and utc_now() >= self._next_clean_up:
            self._next_clean_up = utc_now() + CLEAN_UP_EVERY
            exchange.clean_up()

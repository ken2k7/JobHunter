"""One worker at a time on each computer. Two would answer the same request twice."""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path
from typing import IO

from jobhelper.shared.logging import log_event


class Instance:
    """The system releases the lock itself when the worker stops, also after a crash."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._lock: IO[bytes] | None = None

    @property
    def _request(self) -> Path:
        """A second start leaves this empty file, and the open window takes it away."""
        return self._folder / "show-window"

    @property
    def _farewell(self) -> Path:
        """The same, but the worker should save its place and stop."""
        return self._folder / "quit"

    def acquire(self) -> bool:
        self._folder.mkdir(parents=True, exist_ok=True)
        handle = (self._folder / "running.lock").open("ab")
        try:
            _lock(handle)
        except OSError:
            handle.close()
            return False
        self._lock = handle
        self._request.unlink(missing_ok=True)
        self._farewell.unlink(missing_ok=True)
        return True

    def release(self) -> None:
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def show_first(self, seconds: float = 5) -> bool:
        """Ask the first worker to show its window. ``False`` when it has none."""
        _allow_to_come_forward()
        try:
            self._request.touch()
            limit = time.monotonic() + seconds
            while time.monotonic() < limit:
                if not self._request.exists():
                    return True
                time.sleep(0.1)
            self._request.unlink(missing_ok=True)
        except OSError as error:
            log_event("window_not_shown", error=error)
        return False

    def stop_first(self, seconds: float = 30) -> bool:
        """Before an update or before all data is deleted. ``True`` when no worker is left."""
        limit = time.monotonic() + seconds
        while not self.acquire():
            if time.monotonic() > limit:
                self._farewell.unlink(missing_ok=True)
                return False
            self._farewell.touch()
            time.sleep(0.2)
        self.release()
        return True

    def is_asked_to_show(self) -> bool:
        """The open window looks here about twice a second."""
        return _take(self._request)

    def is_asked_to_quit(self) -> bool:
        return _take(self._farewell)


def _take(request: Path) -> bool:
    try:
        request.unlink()
    except OSError:
        return False
    return True


def _allow_to_come_forward() -> None:
    """Windows lets only the program that the Helper just started pass on the front position."""
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Any program, until the next click.


if sys.platform == "win32":
    import msvcrt

    def _lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def _lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

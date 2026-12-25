"""One copy of the app at a time. A second start hands its link to the first (Section 20)."""

from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from pathlib import Path
from typing import IO

import httpx
from pydantic import BaseModel, ValidationError

from jobhelper.app.security import HOST
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import write_atomic

OPEN_PATH = "/api/instance/open"
_JOB_LINK = re.compile(r"^jobhelper:(?://)?job/([0-9]{1,9})/?$", re.IGNORECASE)


def is_link(text: str) -> bool:
    return text.lower().startswith("jobhelper:")


def job_from_link(text: str) -> int | None:
    """``jobhelper://job/42`` gives 42. Websites can send anything, so nothing else counts."""
    match = _JOB_LINK.match(text)
    return int(match[1]) if match else None


class RunningApp(BaseModel):
    """How a second start reaches the first. This token can only show a job, nothing else."""

    port: int
    token: str
    process_id: int


class OpenRequest(BaseModel):
    job_id: int | None = None


class Instance:
    """Windows releases the lock itself when the app stops, also after a crash."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._lock: IO[bytes] | None = None

    @property
    def _file(self) -> Path:
        return self._folder / "running.json"

    def acquire(self) -> bool:
        self._folder.mkdir(parents=True, exist_ok=True)
        handle = (self._folder / "running.lock").open("ab")
        try:
            _lock(handle)
        except OSError:
            handle.close()
            return False
        self._lock = handle
        self._file.unlink(missing_ok=True)  # Left behind by a crash.
        return True

    def announce(self, port: int, token: str) -> None:
        running = RunningApp(port=port, token=token, process_id=os.getpid())
        write_atomic(self._file, running.model_dump_json().encode())
        if sys.platform != "win32":
            self._file.chmod(0o600)

    def release(self) -> None:
        if self._lock is not None:
            self._file.unlink(missing_ok=True)
            self._lock.close()
            self._lock = None

    def _running(self) -> RunningApp | None:
        try:
            return RunningApp.model_validate_json(self._file.read_bytes())
        except (OSError, ValidationError):
            return None

    def hand_over(self, job_id: int | None, seconds: float = 15) -> bool:
        """Ask the first copy to show itself. It may still be starting, so try for a while."""
        limit = time.monotonic() + seconds
        while time.monotonic() < limit:
            running = self._running()
            if running and _ask_to_open(running, job_id):
                return True
            time.sleep(0.2)
        return False


def _ask_to_open(running: RunningApp, job_id: int | None) -> bool:
    _allow_to_come_forward(running.process_id)
    try:
        # A proxy from the environment must never see a request to this computer.
        with httpx.Client(timeout=3, trust_env=False) as client:
            answer = client.post(
                f"http://{HOST}:{running.port}{OPEN_PATH}",
                json={"job_id": job_id},
                headers={"Authorization": f"Bearer {running.token}"},
            )
        return answer.status_code == 200
    except httpx.HTTPError as error:
        log_event("hand_over_failed", error=error)
        return False


def _allow_to_come_forward(process_id: int) -> None:
    """Windows lets only the program that Dad just started pass on the front position."""
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(process_id)


if sys.platform == "win32":
    import msvcrt

    def _lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def _lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

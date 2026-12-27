"""One laptop for everything: the worker is installed beside this app and works for it alone.

It stays a program of its own, so a search goes on after Dad closes the window. Dad's app still
contains no searching.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import WorkerFolders

QUIT_SECONDS = 45  # The worker saves its place first.


def worker_command(*, wanted: bool = False) -> list[str] | None:
    """The worker that the installer for one laptop puts beside this app."""
    if getattr(sys, "frozen", False):
        program = Path(sys.executable).with_name("worker") / "JobHelperWorker.exe"
        return [str(program)] if program.is_file() else None
    return [sys.executable, "-m", "jobhelper.worker.main"] if wanted else None


@dataclass(frozen=True)
class Companion:
    command: list[str]
    exchange: Path
    data: Path | None = None  # Only for tests and development.

    @property
    def folder(self) -> Path:
        """Where the worker keeps its settings and working copies."""
        return self.data or WorkerFolders.default().root

    def start(self) -> None:
        """If it is running already, the second one stops by itself."""
        self.exchange.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(
                [*self._program(), "--hidden", "--beside-app", str(self.exchange)],
                env=_settings(),
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # Ctrl+C in a terminal is for the app only.
            )
        except OSError as error:  # Dad can still use his saved jobs.
            log_event("companion_not_started", error=error)
        else:
            log_event("companion_started")

    def use_claude(self) -> None:
        """Claude was just connected. The worker looks for this file and goes on with its work."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            WorkerFolders(self.folder).claude_connected.touch()
        except OSError as error:  # Then it goes on by itself, only later.
            log_event("companion_not_told", error=error)

    def stop(self) -> bool:
        try:
            done = subprocess.run(
                [*self._program(), "--quit"],
                env=_settings(),
                stdin=subprocess.DEVNULL,
                timeout=QUIT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0

    def _program(self) -> list[str]:
        return [*self.command, *(["--data", str(self.data)] if self.data else [])]


def _settings() -> dict[str, str]:
    # Without this, a packaged program treats the other one as a part of itself.
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}

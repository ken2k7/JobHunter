"""Finds and runs programs of other companies: Codex and Claude Code."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

STOP_SECONDS = 5.0
SYSTEM_FOLDERS = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))


@dataclass(frozen=True)
class Finished:
    exit_code: int
    stdout: bytes
    stderr: bytes


def _start_options(*, console: bool) -> dict[str, Any]:
    pipes = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.PIPE)
    if sys.platform != "win32":
        # A group of its own, so that all of it can be stopped.
        return {**pipes, "start_new_session": True}
    if not console:
        return {**pipes, "creationflags": subprocess.CREATE_NO_WINDOW}
    look = subprocess.STARTUPINFO()
    look.dwFlags = subprocess.STARTF_USESHOWWINDOW
    look.wShowWindow = 7  # Minimized, so it does not cover what the person is doing.
    return {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": look}


async def start(
    command: Sequence[str | Path],
    folder: Path,
    environment: dict[str, str],
    *,
    longest: int = 2**16,
    console: bool = False,
) -> asyncio.subprocess.Process:
    """An ``OSError`` means that the program could not be started.

    ``console`` gives it a window of its own on Windows, for a question that only a person can
    answer. Then its output is not read here.
    """
    folder.mkdir(parents=True, exist_ok=True)
    return await asyncio.create_subprocess_exec(
        *command, cwd=folder, env=environment, limit=longest, **_start_options(console=console)
    )


async def run(
    command: Sequence[str | Path],
    folder: Path,
    environment: dict[str, str],
    text: bytes = b"",
    *,
    console: bool = False,
) -> Finished:
    process = await start(command, folder, environment, console=console)
    try:
        stdout, stderr = await process.communicate(None if console else text)
    except BaseException:  # Mostly a timeout or a cancelled search.
        await stop_tree(process)
        raise
    return Finished(process.returncode or 0, stdout or b"", stderr or b"")


async def stop_tree(process: asyncio.subprocess.Process) -> None:
    """These programs start others. Stopping only the first one would leave them running."""
    if sys.platform == "win32":
        if process.returncode is None:
            taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(
                    [taskkill, "/T", "/F", "/PID", str(process.pid)],
                    capture_output=True,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=STOP_SECONDS,
                )
    else:
        with suppress(ProcessLookupError, PermissionError):  # It has already ended.
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):  # Closes the pipes.
        await asyncio.wait_for(process.communicate(), STOP_SECONDS)


def _newest_windows_path() -> list[Path]:
    """A program that is open keeps its old PATH, so ask Windows for the one of today."""
    if sys.platform != "win32":
        return []
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            saved = winreg.ExpandEnvironmentStrings(str(winreg.QueryValueEx(key, "Path")[0]))
    except OSError:
        return []
    return [Path(part) for part in saved.split(";") if part.strip()]


def _usual_folders() -> list[Path]:
    """Where installers put programs. An app started from Finder gets a very short PATH, and on
    Windows a program that was installed a moment ago is not on it yet."""
    home = Path.home()
    own = home / ".local" / "bin"
    if sys.platform == "win32":
        programs = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        npm = home / "AppData" / "Roaming" / "npm"
        return [*_newest_windows_path(), own, npm, Path(programs, "nodejs")]

    def version(folder: Path) -> list[int]:
        return [int(part) for part in re.findall(r"\d+", folder.parent.name)]

    nvm = (home / ".nvm" / "versions" / "node").glob("v*/bin")
    return [
        *SYSTEM_FOLDERS,
        home / ".npm-global" / "bin",
        own,
        *sorted(nvm, key=version, reverse=True),
    ]


def search_path(*first: Path) -> str:
    known = os.environ.get("PATH", "")
    parts = [*map(str, first), *known.split(os.pathsep), *map(str, _usual_folders())]
    return os.pathsep.join(part for part in parts if part)


def find(name: str) -> Path | None:
    found = shutil.which(name, path=search_path())
    return Path(found) if found else None

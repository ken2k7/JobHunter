"""The real window of the worker with its icon beside the clock. Only Windows has both."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.tools import ENVIRONMENT, ROOT, until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has the icon")

TITLE = "Job Helper Worker"
TASKKILL = str(Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32" / "taskkill.exe")
CLOSE = 0x0010  # WM_CLOSE, the X of a window.
# When the window does not open, this shows where every thread of the program is.
START = """
import faulthandler
faulthandler.dump_traceback_later(25)
from jobhelper.worker.main import main
raise SystemExit(main())
"""


def command(data: Path) -> list[str]:
    installed = os.environ.get("JOBHELPER_WORKER")
    program = [installed] if installed else [sys.executable, "-c", START]
    return [*program, "--engine", "mock", "--data", str(data)]


def windows() -> dict[int, str]:
    """Every window that can be seen, with its title."""
    user: Any = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
    found: dict[int, str] = {}

    def look(handle: int, _: int) -> bool:
        if user.IsWindowVisible(ctypes.c_void_p(handle)):
            title = ctypes.create_unicode_buffer(200)
            user.GetWindowTextW(ctypes.c_void_p(handle), title, 200)
            found[handle] = title.value
        return True

    kind = ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
        ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p
    )
    user.EnumWindows(kind(look), None)
    return found


def worker_windows() -> list[int]:
    return [handle for handle, title in windows().items() if title == TITLE]


@contextmanager
def open_worker(data: Path) -> Iterator[subprocess.Popen[bytes]]:
    data.mkdir()
    errors = data / "errors.txt"
    with errors.open("wb") as file:
        process = subprocess.Popen(command(data), cwd=ROOT, env=ENVIRONMENT, stderr=file)
        try:
            yield process
        except AssertionError:
            log = data / "logs" / "worker.log"
            seen = sorted(filter(None, windows().values()))
            report = [f"Ended with: {process.poll()}. Windows: {seen}"]
            report += [file.read_text(errors="replace") for file in (errors, log) if file.exists()]
            sys.stderr.write("\n".join(report))
            raise
        finally:
            # In a virtual environment, the program is a child of the one that was started.
            subprocess.run([TASKKILL, "/T", "/F", "/PID", str(process.pid)], capture_output=True)
            process.wait(30)


def test_closing_the_window_keeps_the_worker_beside_the_clock(tmp_path: Path) -> None:
    data = tmp_path / "data"
    with open_worker(data) as process:
        until(worker_windows, 40, "the window opens")
        until((data / "sample-exchange" / "worker" / "heartbeat.json").exists, 20, "a sign of life")
        ctypes.WinDLL("user32").PostMessageW(  # type: ignore[attr-defined]
            ctypes.c_void_p(worker_windows()[0]), CLOSE, None, None
        )
        until(lambda: not worker_windows(), 20, "the window closes")
        assert process.poll() is None, "the worker goes on without its window"
        again = subprocess.run(command(data), cwd=ROOT, env=ENVIRONMENT, timeout=40, check=False)
        assert again.returncode == 0
        until(worker_windows, 20, "a second start shows the same window")

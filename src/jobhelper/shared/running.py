"""Tells the installer that a program is open, so that it asks to close it first."""

from __future__ import annotations

import ctypes
import sys


def mark_running(name: str) -> None:
    """The same name is in ``packaging/installer``. Windows removes the mark with the program."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.CreateMutexW(None, False, name)

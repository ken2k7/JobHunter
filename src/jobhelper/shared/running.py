"""Tells the installer that a program is open, so that it asks to close it first."""

from __future__ import annotations

import ctypes
import sys


def mark_running(name: str) -> None:
    """The same name is in ``packaging/installer``. Windows removes the mark with the program."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.CreateMutexW(None, False, name)


def has_terminal() -> bool:
    """An installed program has none. Its error output can exist, but nobody sees it."""
    return sys.stderr is not None and not getattr(sys, "frozen", False)

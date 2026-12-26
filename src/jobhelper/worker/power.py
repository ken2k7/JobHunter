"""Asks the computer not to sleep while a batch runs (SPEC.md Section 11.10)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager

_CONTINUOUS = 0x80000000
_SYSTEM_REQUIRED = 0x00000001


def _set_state(flags: int) -> None:
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))


def _keep_mac_awake() -> subprocess.Popen[bytes] | None:
    """A small program of macOS does this. It also ends by itself when the worker is gone."""
    if sys.platform != "darwin":
        return None
    try:
        return subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
    except OSError:
        return None


@contextmanager
def stay_awake() -> Iterator[None]:
    """On Windows the request belongs to this thread, so enter and leave on the same one."""
    _set_state(_CONTINUOUS | _SYSTEM_REQUIRED)
    helper = _keep_mac_awake()
    try:
        yield
    finally:
        _set_state(_CONTINUOUS)
        if helper is not None:
            helper.terminate()
            helper.wait()

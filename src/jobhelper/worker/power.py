"""Asks Windows not to sleep while a batch runs (SPEC.md Section 11.10)."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterator
from contextlib import contextmanager

_CONTINUOUS = 0x80000000
_SYSTEM_REQUIRED = 0x00000001


def _set_state(flags: int) -> None:
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))


@contextmanager
def stay_awake() -> Iterator[None]:
    """The request belongs to this thread, so enter and leave on the same one."""
    _set_state(_CONTINUOUS | _SYSTEM_REQUIRED)
    try:
        yield
    finally:
        _set_state(_CONTINUOUS)

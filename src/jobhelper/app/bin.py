"""Puts files where Dad can still get them back (SPEC.md Section 19.5)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

from jobhelper.shared.logging import log_event


def move_to_bin(path: Path) -> None:
    """Raises ``OSError`` when it did not work, for example because Word has a file open."""
    _send(path)
    if path.exists():
        raise OSError("The file is still there")
    log_event("moved_to_bin")


def _send(path: Path) -> None:
    if sys.platform == "win32":
        _windows(path)
    elif sys.platform == "darwin":  # The development computer.
        _mac(path)
    else:
        raise OSError("This computer has no Recycle Bin")


def _windows(path: Path) -> None:
    import pywintypes
    from win32com.shell import shell, shellcon

    options = (
        shellcon.FOF_ALLOWUNDO
        | shellcon.FOF_NOCONFIRMATION
        | shellcon.FOF_NOERRORUI
        | shellcon.FOF_SILENT
        | shellcon.FOF_NOCONFIRMMKDIR
    )
    try:
        code, stopped = shell.SHFileOperation(
            (0, shellcon.FO_DELETE, str(path.absolute()), None, options, None, None)
        )
    except pywintypes.error as error:
        raise OSError("Windows could not delete this") from error
    if code or stopped:
        raise OSError(f"Windows could not delete this ({code})")


def _mac(path: Path) -> None:
    foundation: Any = importlib.import_module("Foundation")  # Comes with pywebview on a Mac.
    address = foundation.NSURL.fileURLWithPath_(str(path.absolute()))
    manager = foundation.NSFileManager.defaultManager()
    done, _, _ = manager.trashItemAtURL_resultingItemURL_error_(address, None, None)
    if not done:
        raise OSError("macOS could not delete this")

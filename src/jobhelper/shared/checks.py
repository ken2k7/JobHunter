"""One line of a setup check, for ``doctor`` in both programs.

Each check says in simple words what is right, or how to fix it.
"""

from __future__ import annotations

import platform
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from jobhelper import __version__

LITTLE_SPACE = 2_000_000_000
TOO_LITTLE_SPACE = 300_000_000


@dataclass(frozen=True)
class Check:
    """``problem`` must be fixed. The worker can also run with a ``note``."""

    name: str
    state: Literal["ok", "note", "problem"]
    text: str


def check_version(name: str) -> Check:
    system = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, platform.system())
    release = platform.mac_ver()[0] if sys.platform == "darwin" else platform.release()
    return Check("Version", "ok", f"{name} {__version__} on {system} {release}.")


def check_space(folder: Path) -> Check:
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return Check("Free space", "note", "It could not be checked.")
    text = f"{free / 1_000_000_000:.1f} GB."
    if free >= LITTLE_SPACE:
        return Check("Free space", "ok", text)
    text += " Delete files that you do not need, so that there are at least 2 GB."
    return Check("Free space", "problem" if free < TOO_LITTLE_SPACE else "note", text)


def all_right(checks: Sequence[Check]) -> bool:
    return not any(check.state == "problem" for check in checks)


def report(checks: Sequence[Check]) -> str:
    """One line for each check, for the terminal."""
    words = {"ok": "OK", "note": "NOTE", "problem": "FIX"}
    return "\n".join(f"{words[c.state]:5}{c.name}: {c.text}" for c in checks)

"""One line of a setup check, for ``doctor`` in both programs.

Each check says in simple words what is right, or how to fix it.
"""

from __future__ import annotations

import importlib
import platform
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from jobhelper import __version__
from jobhelper.shared.logging import log_event
from jobhelper.shared.space import LITTLE_SPACE, TOO_LITTLE_SPACE, free_space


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


def check_parts(name: str, modules: Sequence[str], files: Sequence[Path]) -> Check:
    """An antivirus program can remove a part, or the installation can stop halfway."""
    missing = [path.name for path in files if not path.exists()]
    for module in modules:
        try:
            importlib.import_module(module)
        except Exception as error:  # A library can fail in many ways while it loads.
            log_event("part_missing", part=module, error=error)
            missing.append(module)
    if not missing:
        return Check("Program files", "ok", "Complete.")
    text = (
        f"Missing: {', '.join(missing)}. Install {name} again. If that does not help, look if "
        "the antivirus program removed something."
    )
    return Check("Program files", "problem", text)


def check_space(folder: Path) -> Check:
    free = free_space(folder)
    if free is None:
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

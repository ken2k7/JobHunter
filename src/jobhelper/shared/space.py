"""Stops new files before a disk is completely full (SPEC.md Section 20)."""

from __future__ import annotations

import shutil
from pathlib import Path

LITTLE_SPACE = 2_000_000_000
TOO_LITTLE_SPACE = 300_000_000
ENOUGH_SPACE = 500_000_000
MB = 1_000_000


def free_space(folder: Path) -> int | None:
    """``None`` when it cannot be found out. That is no reason to stop."""
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def space_needed_mb(*folders: Path) -> int:
    """How much must be freed before anything new is saved. 0 means that all is well."""
    least = min((f for f in map(free_space, folders) if f is not None), default=LITTLE_SPACE)
    return 0 if least >= TOO_LITTLE_SPACE else -(-(ENOUGH_SPACE - least) // MB)

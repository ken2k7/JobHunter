"""Start with Windows (SPEC.md Section 17.6). Off until the Helper turns it on."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

HIDDEN = "--hidden"
_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "JobHelperWorker"


def start_command() -> str:
    """What Windows runs after the Helper signs in: the worker beside the clock, no window."""
    program = Path(sys.executable)
    if getattr(sys, "frozen", False):  # The installed program.
        return subprocess.list2cmdline([str(program), HIDDEN])
    quiet = program.with_name("pythonw.exe")  # Shows no black terminal window.
    chosen = quiet if quiet.is_file() else program
    return subprocess.list2cmdline([str(chosen), "-m", "jobhelper.worker.main", HIDDEN])


class StartWithWindows:
    """Uses the current user's own part of the registry, so no administrator is needed."""

    def __init__(self, registry: Any = None) -> None:
        if registry is None and sys.platform == "win32":
            import winreg

            registry = winreg
        self._registry = registry

    @property
    def available(self) -> bool:
        return self._registry is not None

    def is_on(self) -> bool:
        """A command for an old place of the program would not work, so it counts as off."""
        if not self.available:
            return False
        reg = self._registry
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, _KEY) as key:
                return bool(reg.QueryValueEx(key, _NAME)[0] == start_command())
        except OSError:
            return False

    def turn(self, on: bool) -> None:
        if not self.available:
            return
        reg = self._registry
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, _KEY, 0, reg.KEY_SET_VALUE) as key:
            if on:
                reg.SetValueEx(key, _NAME, 0, reg.REG_SZ, start_command())
                return
            try:
                reg.DeleteValue(key, _NAME)
            except FileNotFoundError:
                return  # It was off already.

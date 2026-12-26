"""The setup checks of the worker, for ``doctor`` and for "Test connection" in the window.

Each check says in simple words what is right, or how to fix it.
"""

from __future__ import annotations

import asyncio
import platform
import shutil
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Literal

from jobhelper import __version__
from jobhelper.shared.config import ConfigError, WorkerConfig
from jobhelper.shared.engines.base import AIEngine, EngineHealth
from jobhelper.shared.exchange import ExchangeError, WorkerExchange
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker import build
from jobhelper.worker.keys import has_gemini_key
from jobhelper.worker.verify.browser import BROWSER_NAMES, installed_channel

ENGINE_NAMES = {"mock": "Sample data", "codex": "Codex", "gemini": "Gemini"}
ENGINE_SECONDS = 60
LITTLE_SPACE = 2_000_000_000
TOO_LITTLE_SPACE = 300_000_000
FILES_LOOKED_AT = 500

# Windows and macOS mark files that are still only in the cloud.
_ONLY_IN_CLOUD_WINDOWS = 0x1000 | 0x40000 | 0x400000  # Offline, recall on open or on read.
_ONLY_IN_CLOUD_MAC = 0x40000000  # SF_DATALESS

_CODEX_FIXES = {
    "not_installed": 'Install Node.js. Then open a terminal and run "npm install -g '
    '@openai/codex".',
    "not_signed_in": 'Open a terminal, run "codex login" and choose "Sign in with ChatGPT".',
    "usage_exhausted": "The Codex use of your account is finished for now. Try again later.",
    "rate_limited": "Codex is busy. Wait a few minutes and try again.",
    "blocked_by_admin": "The ChatGPT workspace does not allow Codex. Ask its administrator.",
    "timeout": "Codex did not answer in time. Try again.",
    "network": "Codex cannot be reached. Check the internet connection.",
}
_GEMINI_FIXES = {
    "not_signed_in": "Save a working Gemini key in this window.",
    "usage_exhausted": "The monthly limit for Gemini is reached.",
    "rate_limited": "Gemini is busy. Wait a few minutes and try again.",
    "timeout": "Gemini did not answer in time. Try again.",
    "network": "Gemini cannot be reached. Check the internet connection.",
}


def engine_problem(engine: str, code: str | None) -> str:
    """What the Helper can do about an error code of an engine."""
    fixes = _GEMINI_FIXES if engine == "gemini" else _CODEX_FIXES
    name = ENGINE_NAMES.get(engine, engine)
    return fixes.get(code or "", f"{name} does not work now. Try again, or look in the log.")


@dataclass(frozen=True)
class Check:
    """``problem`` must be fixed. The worker can also run with a ``note``."""

    name: str
    state: Literal["ok", "note", "problem"]
    text: str


# --- Shared folder ------------------------------------------------------------------------


def _write_test(folder: Path) -> None:
    """The same steps as for real files. The names start with a dot, so nobody reads them."""
    first = folder / f".jobhelper-test-{uuid.uuid4().hex}.tmp"
    second = first.with_suffix(".done")
    try:
        first.write_bytes(b"test")
        first.replace(second)
        if second.read_bytes() != b"test":
            raise OSError("The test file was changed")
    finally:
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)


def is_only_in_cloud(path: Path) -> bool:
    try:
        info = path.stat()
    except OSError:
        return False
    if sys.platform == "win32":
        return bool(info.st_file_attributes & _ONLY_IN_CLOUD_WINDOWS)
    return bool(getattr(info, "st_flags", 0) & _ONLY_IN_CLOUD_MAC)


def _files(folder: Path) -> Iterator[Path]:
    for name in ("", "requests", "cancel", "acks", "status", "results", "worker"):
        part = folder / name
        if part.is_dir():
            yield from part.iterdir()


def _keep_offline() -> str:
    if sys.platform == "win32":
        return 'Right-click the folder in File Explorer and choose "Always keep on this device".'
    return "Right-click the folder in Finder and choose to keep it on this computer."


def check_folder(config: WorkerConfig) -> list[Check]:
    name = "Shared folder"
    if not config.exchange_folder:
        if config.engine.name == "mock":
            return [Check(name, "note", "Not chosen yet. Sample data works without it.")]
        return [Check(name, "problem", 'Open Job Helper Worker and press "Choose folder".')]
    folder = Path(config.exchange_folder)
    if not folder.is_dir():
        return [
            Check(
                name,
                "problem",
                f"{folder} cannot be found. Start OneDrive or Google Drive, or press "
                '"Choose folder" and select it again.',
            )
        ]
    checks = [Check(name, "ok", str(folder))]
    try:
        WorkerExchange(folder).check_protocol()
    except ExchangeError:
        text = "Dad's app is newer than this program. Install the newest Job Helper Worker."
        checks.append(Check("Version of the shared folder", "problem", text))
    try:
        _write_test(folder)
    except OSError as error:
        log_event("folder_test_failed", error=error)
        text = "Files cannot be saved here. Check that you may edit the folder and have space."
        checks.append(Check("Saving files", "problem", text))
    else:
        checks.append(Check("Saving files", "ok", "A test file was saved, renamed and deleted."))
    try:
        cloud_only = any(is_only_in_cloud(path) for path in islice(_files(folder), FILES_LOOKED_AT))
    except OSError:
        cloud_only = False
    if cloud_only:
        text = f"Some files are online only. {_keep_offline()}"
        checks.append(Check("Offline copy", "note", text))
    else:
        checks.append(Check("Offline copy", "ok", "No file is online only."))
    return checks


# --- AI -----------------------------------------------------------------------------------


async def _health(engine: AIEngine) -> EngineHealth:
    try:
        return await asyncio.wait_for(engine.check(), ENGINE_SECONDS)
    except TimeoutError:
        return EngineHealth(ready=False, code="timeout")
    except Exception as error:
        log_event("engine_check_failed", error=error)
        return EngineHealth(ready=False, code="unknown")


async def _check_codex(config: WorkerConfig, engine: AIEngine | ConfigError) -> list[Check]:
    chosen = config.engine.name == "codex"
    bad: Literal["note", "problem"] = "problem" if chosen else "note"
    if isinstance(engine, ConfigError):
        return [Check("Codex", bad, str(engine))]
    health = await _health(engine)
    later = "" if chosen else " (needed only for real searches)"
    if health.code == "not_installed":
        fix = engine_problem("codex", "not_installed") + later
        return [
            Check("Codex program", bad, fix),
            Check("Codex sign-in", bad, "This is checked when Codex is installed."),
        ]
    installed = Check("Codex program", "ok", "Installed.")
    if health.ready:
        return [installed, Check("Codex sign-in", "ok", "Signed in.")]
    detail = f" ({health.detail})" if health.detail else ""
    text = engine_problem("codex", health.code) + detail + later
    return [installed, Check("Codex sign-in", bad, text)]


async def _check_gemini(config: WorkerConfig, engine: AIEngine | ConfigError) -> list[Check]:
    checks = []
    try:
        saved = has_gemini_key()
        text = "Saved." if saved else engine_problem("gemini", "not_signed_in")
    except ConfigError as error:
        saved, text = False, str(error)
    checks.append(Check("Gemini key", "ok" if saved else "problem", text))
    limit = config.gemini.stop_qar
    if limit > 0:
        checks.append(Check("Gemini monthly limit", "ok", f"{limit:g} QAR."))
    else:
        text = "The limit is 0 QAR, so Gemini is not used. Change the limit, or choose Codex."
        checks.append(Check("Gemini monthly limit", "problem", text))
    if saved and limit > 0:
        if isinstance(engine, ConfigError):
            return [*checks, Check("Gemini", "problem", str(engine))]
        health = await _health(engine)
        detail = f" ({health.detail})" if health.detail else ""
        text = "It answers." if health.ready else engine_problem("gemini", health.code) + detail
        checks.append(Check("Gemini", "ok" if health.ready else "problem", text))
    return checks


# --- Everything else ----------------------------------------------------------------------


def _check_browser(channel: str | None) -> Check:
    if channel:
        return Check("Browser", "ok", f"{BROWSER_NAMES[channel]} opens pages that need it.")
    text = "Install Microsoft Edge or Google Chrome. Without one, some company pages are skipped."
    return Check("Browser", "note", text)


def _check_sources(config: WorkerConfig) -> Check:
    boards = sum(config.boards.values())
    parts = [f"{boards} job websites"] if boards else []
    if config.sources.employers and any(config.adapters.values()):
        parts.append("company websites")
    if config.sources.web_research:
        parts.append("web research")
    if parts:
        return Check("Sources", "ok", f"On: {', '.join(parts)}.")
    return Check("Sources", "problem", 'Turn on at least one source under "Sources".')


def _check_space(folder: Path) -> Check:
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


def _version() -> str:
    system = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, platform.system())
    release = platform.mac_ver()[0] if sys.platform == "darwin" else platform.release()
    return f"Job Helper Worker {__version__} on {system} {release}."


async def run_checks(config: WorkerConfig, folders: WorkerFolders) -> list[Check]:
    """Leaves nothing behind in the shared folder. The test file is deleted again."""

    def engine(name: Literal["codex", "gemini"]) -> AIEngine | ConfigError:
        chosen = config.engine.model_copy(update={"name": name})
        try:
            return build.make_engine(config.model_copy(update={"engine": chosen}), folders)
        except ConfigError as error:
            return error

    checks = [Check("Version", "ok", _version())]
    if config.engine.name == "mock":
        text = "Sample data is on. All jobs are made up. Choose Codex for real searches."
        checks.append(Check("AI", "note", text))
    else:
        checks.append(Check("AI", "ok", f"{ENGINE_NAMES[config.engine.name]} is chosen."))
    checks += check_folder(config)
    if config.engine.name == "gemini":
        checks += await _check_gemini(config, engine("gemini"))
    else:
        checks += await _check_codex(config, engine("codex"))
    checks.append(_check_browser(installed_channel()))
    checks.append(_check_sources(config))
    checks.append(_check_space(folders.root))
    return checks


def all_right(checks: Sequence[Check]) -> bool:
    return not any(check.state == "problem" for check in checks)


def report(checks: Sequence[Check]) -> str:
    """One line for each check, for the terminal."""
    words = {"ok": "OK", "note": "NOTE", "problem": "FIX"}
    return "\n".join(f"{words[c.state]:5}{c.name}: {c.text}" for c in checks)

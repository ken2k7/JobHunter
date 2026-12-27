"""The setup checks of the worker, for ``doctor`` and for "Test connection" in the window.

Each check says in simple words what is right, or how to fix it.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Literal

from jobhelper.shared.checks import Check, check_parts, check_space, check_version
from jobhelper.shared.config import APP_DEFAULTS, WORKER_DEFAULTS, ConfigError, WorkerConfig
from jobhelper.shared.engines.base import AIEngine, EngineHealth
from jobhelper.shared.exchange import ExchangeError, WorkerExchange
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import WorkerFolders, resource_folder
from jobhelper.worker import build
from jobhelper.worker.keys import has_gemini_key
from jobhelper.worker.verify.browser import BROWSER_NAMES, installed_channel

ENGINE_NAMES = {"mock": "Sample data", "claude": "Claude", "codex": "Codex", "gemini": "Gemini"}
ENGINE_SECONDS = 60
_PAGE = """<html><head><script type="application/ld+json">{"@context": "https://schema.org",
"@type": "JobPosting", "title": "Driver"}</script></head><body><main><h1>Driver</h1>
<p>We look for a driver who knows the city and likes to work with people.</p></main>
</body></html>"""
FILES_LOOKED_AT = 500

# Windows and macOS mark files that are still only in the cloud.
_ONLY_IN_CLOUD_WINDOWS = 0x1000 | 0x40000 | 0x400000  # Offline, recall on open or on read.
_ONLY_IN_CLOUD_MAC = 0x40000000  # SF_DATALESS

_CONNECT_CLAUDE = 'Open Job Helper, then Settings, and press "Connect Claude".'
_CLAUDE_FIXES = {
    "not_installed": _CONNECT_CLAUDE,
    "not_signed_in": _CONNECT_CLAUDE,
    "usage_exhausted": "The limit of the Claude plan is used up for now. Work goes on by itself.",
    "rate_limited": "Claude is busy. Work goes on by itself in some minutes.",
    "blocked_by_admin": f"This Claude account needs Claude Pro. Then: {_CONNECT_CLAUDE}",
    "timeout": "Claude did not answer in time. Try again.",
    "network": "Claude cannot be reached. Check the internet connection.",
}
_CODEX_FIXES = {
    "not_installed": "Open PowerShell and run: "
    'powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"'
    if sys.platform == "win32"
    else 'Open Terminal and run "brew install --cask codex".',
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
    fixes = {"claude": _CLAUDE_FIXES, "gemini": _GEMINI_FIXES}.get(engine, _CODEX_FIXES)
    name = ENGINE_NAMES.get(engine, engine)
    return fixes.get(code or "", f"{name} does not work now. Try again, or look in the log.")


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


async def _check_program(
    kind: Literal["claude", "codex"], config: WorkerConfig, engine: AIEngine | ConfigError
) -> list[Check]:
    chosen = config.engine.name == kind
    name = ENGINE_NAMES[kind]
    bad: Literal["note", "problem"] = "problem" if chosen else "note"
    if isinstance(engine, ConfigError):
        return [Check(name, bad, str(engine))]
    health = await _health(engine)
    later = "" if chosen else " (needed only for real searches)"
    if health.code == "not_installed":
        fix = engine_problem(kind, "not_installed") + later
        return [
            Check(f"{name} program", bad, fix),
            Check(f"{name} sign-in", bad, f"This is checked when {name} is installed."),
        ]
    installed = Check(f"{name} program", "ok", "Installed.")
    if health.ready:
        return [installed, Check(f"{name} sign-in", "ok", "Signed in.")]
    detail = f" ({health.detail})" if health.detail else ""
    text = engine_problem(kind, health.code) + detail + later
    return [installed, Check(f"{name} sign-in", bad, text)]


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
        text = "The limit is 0 QAR, so Gemini is not used. Change the limit, or choose another AI."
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


def _check_parts() -> Check:
    modules = ["google.genai", "jobspy", "keyring", "playwright.async_api", "webview"]
    if sys.platform == "win32":
        modules += ["clr", "pystray"]
    config = resource_folder("config")
    files = [config / WORKER_DEFAULTS, config / APP_DEFAULTS, resource_folder("fixtures")]
    check = check_parts("Job Helper Worker", modules, files)
    if check.state == "ok" and not can_read_pages():
        text = "Company pages cannot be read. Install Job Helper Worker again."
        return Check(check.name, "problem", text)
    return check


def can_read_pages() -> bool:
    """These libraries need files of their own, which are missed only while a page is read."""
    from jobhelper.worker.sources.generic_page import read_posting

    return read_posting(_PAGE, "https://example.com/job").title == "Driver"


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


async def run_checks(config: WorkerConfig, folders: WorkerFolders) -> list[Check]:
    """Leaves nothing behind in the shared folder. The test file is deleted again."""

    def engine(name: Literal["claude", "codex", "gemini"]) -> AIEngine | ConfigError:
        chosen = config.engine.model_copy(update={"name": name})
        try:
            return build.make_engine(config.model_copy(update={"engine": chosen}), folders)
        except ConfigError as error:
            return error

    checks = [check_version("Job Helper Worker"), _check_parts()]
    if config.engine.name == "mock":
        text = "Sample data is on. All jobs are made up. Choose another AI for real searches."
        checks.append(Check("AI", "note", text))
    else:
        checks.append(Check("AI", "ok", f"{ENGINE_NAMES[config.engine.name]} is chosen."))
    checks += check_folder(config)
    if config.engine.name == "gemini":
        checks += await _check_gemini(config, engine("gemini"))
    elif config.engine.name == "claude":
        checks += await _check_program("claude", config, engine("claude"))
    else:
        checks += await _check_program("codex", config, engine("codex"))
    checks.append(_check_browser(installed_channel()))
    checks.append(_check_sources(config))
    checks.append(check_space(folders.root))
    return checks

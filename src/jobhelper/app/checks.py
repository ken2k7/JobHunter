"""``jobhelper doctor``: what is set up on Dad's laptop, and how to fix what is missing.

It only looks. A small hidden test file in each folder is deleted again.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from jobhelper.app.companion import worker_command
from jobhelper.app.db.connection import (
    DatabaseDamagedError,
    DatabaseTooNewError,
    DatabaseUnavailableError,
)
from jobhelper.app.db.store import Database
from jobhelper.app.services.chat_key import ChatTest
from jobhelper.app.services.connection import HelperState, can_write
from jobhelper.app.state import AppState
from jobhelper.app.windows import has_webview
from jobhelper.shared.checks import Check, check_parts, check_space, check_version
from jobhelper.shared.config import load_app_config
from jobhelper.shared.engines.claude import ClaudeCode
from jobhelper.shared.paths import AppFolders, resource_folder

_HELPER: dict[HelperState, tuple[str, str]] = {
    "not_connected": ("problem", 'Open Settings in Job Helper and press "Choose folder".'),
    "folder_missing": (
        "problem",
        "The shared folder cannot be found. Start OneDrive or Google Drive, or choose it again "
        "in Settings.",
    ),
    "update_needed": ("problem", "The Helper's laptop is newer. Install the newest Job Helper."),
    "off": ("note", "The Helper's laptop has not answered in the last minutes. Turn it on."),
    "needs_help": (
        "note",
        'The Helper\'s laptop is on. Open Job Helper Worker there and press "Test connection".',
    ),
    "resting": ("note", "The AI has reached its limit. The search goes on by itself."),
    "working": ("ok", "The Helper's laptop is working on a search."),
    "ready": ("ok", "The Helper's laptop is ready."),
}
# When the worker is beside this app. Everything else means the same.
_HERE: dict[HelperState, tuple[str, str]] = {
    "off": ("note", "Job Helper Worker is not running. Opening Job Helper starts it."),
    "needs_help": (
        "note",
        'Open Job Helper Worker in the Start menu and press "Test connection".',
    ),
    "working": ("ok", "A search is running."),
    "ready": ("ok", "Ready to search."),
}
_CHAT = {
    "not_signed_in": "Google does not accept the key. Paste a new one in Settings > AI chat.",
    "network": "Google cannot be reached. Check the internet connection.",
    "timeout": "Google did not answer in time. Try again.",
    "rate_limited": "Google is busy, or the free limit is reached. Try again later.",
    "usage_exhausted": "The limit of this key is reached. Look at it in Google AI Studio.",
    "blocked_by_admin": "This Google account may not use Gemini. Use a personal account.",
}


def _modules() -> list[str]:
    """Libraries that are loaded only when they are needed, so a missing one shows up late."""
    found = ["docxtpl", "google.genai", "keyring", "openpyxl", "PIL.Image", "pypdf", "webview"]
    if sys.platform == "win32":
        found += ["pythoncom", "win32com.client", "win32com.shell.shell", "clr"]
    return found


def _files() -> list[Path]:
    return [
        resource_folder("ui") / "dist" / "index.html",
        resource_folder("templates") / "resume_default.docx",
        resource_folder("config") / "app.default.toml",
        resource_folder("fixtures") / "sample_jobs" / "result.json",
    ]


def _check_chat(state: AppState, test: ChatTest | None) -> Check:
    if test is None:
        text = "No key is saved. The chat is optional. Add a key in Settings > AI chat."
        return Check("AI chat", "note", text)
    if test.ready:
        return Check("AI chat", "ok", f"The key works with {state.spending.model}.")
    if test.model_missing:
        others = ", ".join(test.models) or "none that this version knows"
        text = f"The key cannot use {state.spending.model}. Choose another model: {others}."
        return Check("AI chat", "problem", text)
    text = _CHAT.get(test.code or "", "The chat does not work now. Try again later.")
    return Check("AI chat", "problem", text)


def _check_claude(state: AppState) -> Check:
    """This starts Claude Code for a moment, but asks Claude nothing."""
    if asyncio.run(ClaudeCode(state.folders.claude_empty).check()).ready:
        return Check("Claude", "ok", "Connected.")
    return Check("Claude", "note", 'Open Settings in Job Helper and press "Connect Claude".')


def _check_records(state: AppState) -> list[Check]:
    checks = []
    if state.settings.read().setup_complete:
        checks.append(Check("Setup", "ok", "Finished."))
    else:
        checks.append(Check("Setup", "note", "Not finished yet. Open Job Helper to continue."))
    here = state.own_exchange is not None
    now = state.connection.state()
    kind, text = (_HERE.get(now) if here else None) or _HELPER[now]
    folder = state.connection.folder
    if folder is not None and folder.is_dir() and not can_write(folder):
        kind, text = "problem", "Files cannot be saved in the shared folder. Check its rights."
    checks.append(Check("Searching" if here else "Shared folder", kind, text))  # type: ignore[arg-type]
    if here:
        checks.append(_check_claude(state))
    else:
        checks.append(_check_chat(state, state.chat_key.test()))
    return checks


def run_checks(folders: AppFolders) -> list[Check]:
    checks = [check_version("Job Helper"), check_parts("Job Helper", _modules(), _files())]
    if not has_webview():
        text = "Install the Microsoft Edge WebView2 Runtime. The window of Job Helper needs it."
        checks.append(Check("Window", "problem", text))
    files = folders.files_root
    existing = next(path for path in (files, *files.parents) if path.exists())
    if can_write(existing):
        checks.append(Check("Files", "ok", f"{files}."))
    else:
        checks.append(Check("Files", "problem", f"Nothing can be saved in {files}."))
    if folders.database.is_file():
        try:
            db = Database(folders.database, folders.backups)
        except DatabaseTooNewError:
            text = "Your data comes from a newer version. Install the newest Job Helper."
            checks.append(Check("Your data", "problem", text))
        except DatabaseUnavailableError:
            text = "The data cannot be opened now. Free some space, or restart the laptop."
            checks.append(Check("Your data", "problem", text))
        except DatabaseDamagedError:
            text = "The data cannot be read. Open Job Helper, which offers the latest backup."
            checks.append(Check("Your data", "problem", text))
        else:
            try:
                checks.append(Check("Your data", "ok", "It can be read."))
                gemini = load_app_config(folders.config).gemini
                own = folders.data_root / "exchange" if worker_command() else None
                state = AppState(folders=folders, db=db, gemini=gemini, own_exchange=own)
                checks += _check_records(state)
                checks.append(_check_word(state))
            finally:
                db.close()
    else:
        text = "Nothing is saved yet. Open Job Helper to start the setup."
        checks.append(Check("Your data", "note", text))
    checks.append(check_space(folders.data_root))
    return checks


def _check_word(state: AppState) -> Check:
    if state.word.is_installed():
        return Check("Microsoft Word", "ok", "Installed.")
    text = "Not found. Job Helper works without it, but cannot count pages or make PDF files."
    return Check("Microsoft Word", "note", text)

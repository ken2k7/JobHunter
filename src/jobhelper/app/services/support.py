"""A problem report that Dad can send to his Helper without sending anything private."""

from __future__ import annotations

import platform
import re
import sys
from collections.abc import Iterator
from typing import TYPE_CHECKING

from pydantic import BaseModel

from jobhelper import __version__
from jobhelper.app.db.connection import schema_version
from jobhelper.shared.logging import read_log
from jobhelper.shared.paths import unique_path, write_atomic
from jobhelper.shared.privacy import redact
from jobhelper.shared.space import MB, free_space

if TYPE_CHECKING:
    from jobhelper.app.state import AppState

LOG_LINES = 300
# The names of files in the shared folder can contain the name of a computer or person.
_FILE_FIELD = re.compile(r"\bfile=\S+")


class SupportReport(BaseModel):
    name: str
    text: str  # Dad can read all of it before he sends it.


def _facts(state: AppState) -> Iterator[tuple[str, object]]:
    """Numbers and codes only. No path, because Windows puts Dad's name in it."""
    settings = state.settings.read()
    yield "Version", __version__
    yield "System", f"{platform.system()} {platform.release()} {platform.version()}"
    yield "Python", platform.python_version()
    yield "Mode", f"{state.mode}{', sample data' if state.sample_data else ''}"
    yield "Setup", "finished" if settings.setup_complete else f"at step {settings.setup_step}"
    yield "Helper", state.connection.state()
    yield "Chat key", "saved" if state.is_chat_connected() else "none"
    yield "Chat limit", state.spending.info().state
    yield "Word", "found" if state.word.is_installed() else "not found"
    yield "Excel file", state.tracker.info().state
    for name, folder in (("data", state.folders.data_root), ("files", state.folders.files_root)):
        free = free_space(folder)
        yield f"Free space for {name}", "unknown" if free is None else f"{free // MB} MB"
    with state.db.reading() as connection:
        yield "Database version", schema_version(connection)
        for table in ("jobs", "batches", "employers", "files", "chat_messages"):
            count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            yield f"Number of {table}", count
        rows = connection.execute(
            "SELECT files_state, COUNT(*) AS number FROM jobs GROUP BY files_state"
        ).fetchall()
        for row in rows:
            yield f"Jobs with files {row['files_state']}", row["number"]
        rows = connection.execute(
            "SELECT type, state, stage, error_code, created_at FROM requests "
            "ORDER BY created_at DESC LIMIT 10"
        ).fetchall()
        for row in rows:
            parts = (row["type"], row["state"], row["stage"], row["error_code"])
            yield f"Request of {row['created_at']}", " ".join(str(p) for p in parts if p)


def write_report(state: AppState) -> SupportReport:
    now = state.clock().astimezone()
    lines = [f"Job Helper problem report, {now:%Y-%m-%d %H:%M}", ""]
    lines += [f"{name}: {value}" for name, value in _facts(state)]
    lines += ["", "Newest events:"]
    events = list(read_log(state.folders.logs, "app.log"))[-LOG_LINES:]
    lines += [_FILE_FIELD.sub("file=(name removed)", line) for line in events]
    text = redact("\n".join(lines) + "\n", state.contacts.read())
    folder = state.folders.files_root
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, f"Problem report {now:%Y-%m-%d %H%M}", ".txt")
    # Windows Notepad and mail programs know the kind of text by this mark.
    write_atomic(path, text.encode("utf-8-sig" if sys.platform == "win32" else "utf-8"))
    state.show_in_folder(path)
    return SupportReport(name=path.name, text=text)

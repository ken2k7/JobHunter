"""What happens when Dad's records cannot be opened (SPEC.md Section 20).

A damaged file is always kept. The newest good backup is used only after Dad has agreed.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from jobhelper.app.db.connection import (
    DatabaseDamagedError,
    DatabaseTooNewError,
    DatabaseUnavailableError,
    newest_backup,
    restore,
)
from jobhelper.app.db.store import Database
from jobhelper.app.services.settings import EXCEL_IS_NEWER, RESTORED_FROM, write_value
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import AppFolders
from jobhelper.shared.space import space_needed_mb


class StartError(RuntimeError):
    """The app cannot start. The message is safe to show."""


def full_disk_text(folders: AppFolders) -> str:
    needed = max(space_needed_mb(folders.data_root, folders.files_root), 200)
    return (
        "This laptop has no space left, so Job Helper can't save anything. Your saved jobs are "
        f"safe. Delete files that you don't need, at least {needed} MB. Then open Job Helper again."
    )


def _question(made: datetime) -> str:
    day = f"{made.day} {made:%B %Y, %H:%M}"
    return (
        "Job Helper can't read its data.\n\n"
        f"I can use the backup from {day}. Changes after that time will be missing, such as "
        "statuses, notes, chats and new jobs. Your resumes and other files stay as they are. "
        "The damaged data is kept, so your Helper can look at it.\n\n"
        "Use this backup?"
    )


def open_records(folders: AppFolders, ask: Callable[[str], bool]) -> Database:
    try:
        return Database(folders.database, folders.backups)
    except DatabaseTooNewError:
        text = "Your data was saved by a newer version of Job Helper. Please install that version."
        raise StartError(text) from None
    except DatabaseUnavailableError as error:
        log_event("database_unavailable", reason=error.reason)
        if error.reason == "disk_full":
            raise StartError(full_disk_text(folders)) from None
        text = (
            "Job Helper can't open its data now. Nothing was changed. Restart the laptop and try "
            "again. If that doesn't help, ask your Helper."
        )
        raise StartError(text) from None
    except DatabaseDamagedError:
        log_event("database_damaged")
    found = newest_backup(folders.backups)
    if found is None:
        text = "Job Helper can't read its data, and there is no backup. Nothing was deleted."
        raise StartError(f"{text} Please ask your Helper.")
    if not ask(_question(datetime.fromtimestamp(found.stat().st_mtime).astimezone())):
        raise StartError("Nothing was changed. Please ask your Helper before you try again.")
    return _use_backup(folders, found)


def _use_backup(folders: AppFolders, backup: Path) -> Database:
    made = datetime.fromtimestamp(backup.stat().st_mtime).astimezone()
    try:
        kept = restore(backup, folders.database)
        db = Database(folders.database, folders.backups)
        with db.writing() as connection:
            write_value(connection, RESTORED_FROM, made.isoformat(timespec="minutes"))
            # New jobs will get numbers that the Excel file already uses for lost ones.
            write_value(connection, EXCEL_IS_NEWER, True)
    except (OSError, DatabaseDamagedError, DatabaseUnavailableError) as error:
        log_event("restore_failed", error=error)
        text = "The backup could not be used. Nothing was deleted. Please ask your Helper."
        raise StartError(text) from None
    log_event("database_restored", kept=kept.name if kept else None)
    return db

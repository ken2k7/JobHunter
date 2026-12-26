"""Deleting chats, one job, or everything (SPEC.md Section 19.5)."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from jobhelper.app.companion import Companion
from jobhelper.app.db.connection import newest_backup
from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.chat import Chats
from jobhelper.app.services.connection import Connection
from jobhelper.app.services.files import full_path
from jobhelper.shared.exchange import AppExchange
from jobhelper.shared.logging import log_event
from jobhelper.shared.paths import AppFolders

NAMES_SHOWN = 50


class DataInfo(BaseModel):
    """What there is, so that Dad sees what would be deleted."""

    files_folder: str
    last_backup_at: datetime | None
    jobs: int
    chats: int  # Jobs with at least one question.
    questions: int
    files: int  # In all folders of this app inside Documents.
    shared_files: int  # In the shared folder. 0 when it can't be reached.
    shared_folder_found: bool


class JobDeletion(BaseModel):
    folder: str | None  # ``None`` when no files were made.
    files: list[str]  # Everything in the folder, also what Dad put there himself.
    more_files: int
    questions: int


@dataclass
class Wipe:
    """Everything of this app. It runs after the app has closed its own files."""

    folders: AppFolders
    move_to_bin: Callable[[Path], None]
    exchange: AppExchange | None
    requests: dict[str, bool]  # ID, and if the request is finished.
    companion: Companion | None = None
    left: list[str] = field(default_factory=list)

    def run(self) -> str:
        self._clean_exchange()
        if self.companion is not None:
            self.companion.stop()  # It would write new files. What it still uses is left over.
            self._erase(self.companion.folder)
        for path in owned_items(self.folders):
            self._remove(path)
        with suppress(OSError):  # Dad's own files stay, and then the folder stays too.
            self.folders.files_root.rmdir()
        self._erase(self.folders.data_root)
        if not self.left:
            return "All Job Helper data was deleted from this laptop."
        items = "\n".join(self.left)
        return f"Most data was deleted. Please close and delete these yourself:\n\n{items}"

    def _erase(self, folder: Path) -> None:
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
        except OSError:
            self.left.append(str(folder))

    def _remove(self, path: Path) -> None:
        try:
            self.move_to_bin(path)
        except OSError:
            self.left.append(str(path))

    def _clean_exchange(self) -> None:
        if self.exchange is None or not self.requests:
            return
        if not self.exchange.root.is_dir():
            self.left.append(str(self.exchange.root))
            return
        try:
            for request_id, is_finished in self.requests.items():
                self.exchange.forget(request_id, is_finished=is_finished)
        except OSError:
            self.left.append(str(self.exchange.root))


def owned_items(folders: AppFolders) -> list[Path]:
    """Only what this app made in Documents. Other files beside it are Dad's own."""
    root = folders.files_root
    if not root.is_dir():
        return []
    tracker = folders.tracker
    reports = root.glob("Problem report *.txt")
    copies = (p for p in root.glob(f"{tracker.stem}*{tracker.suffix}") if p != tracker)
    items = [folders.jobs, folders.original_resume, folders.backups, tracker, *copies, *reports]
    return [path for path in items if path.exists()]


def count_files(paths: Iterable[Path]) -> int:
    return sum(1 if path.is_file() else count_files(path.iterdir()) for path in paths)


class Cleanup:
    def __init__(
        self,
        db: Database,
        folders: AppFolders,
        chats: Chats,
        connection: Connection,
        events: EventHub,
        move_to_bin: Callable[[Path], None],
    ) -> None:
        self._db = db
        self._folders = folders
        self._chats = chats
        self._connection = connection
        self._events = events
        self._move_to_bin = move_to_bin

    def info(self) -> DataInfo:
        with self._db.reading() as connection:
            jobs = _count(connection, "SELECT COUNT(*) FROM jobs")
            chats = _count(connection, "SELECT COUNT(DISTINCT chat_id) FROM chat_messages")
            questions = _count(connection, "SELECT COUNT(*) FROM chat_messages WHERE role = 'user'")
        exchange = self._connection.exchange()
        found = exchange is not None and exchange.root.is_dir()
        backup = newest_backup(self._folders.backups)
        return DataInfo(
            files_folder=str(self._folders.files_root),
            last_backup_at=datetime.fromtimestamp(backup.stat().st_mtime).astimezone()
            if backup
            else None,
            jobs=jobs,
            chats=chats,
            questions=questions,
            files=count_files(owned_items(self._folders)),
            shared_files=exchange.count_files(self._requests()) if exchange and found else 0,
            shared_folder_found=found,
        )

    def _requests(self) -> dict[str, bool]:
        with self._db.reading() as connection:
            rows = connection.execute("SELECT id, finished_at FROM requests").fetchall()
        return {row["id"]: row["finished_at"] is not None for row in rows}

    def delete_chats(self) -> None:
        self._chats.stop_all()
        with self._db.writing() as connection:
            connection.execute("DELETE FROM chats")
        log_event("chats_deleted")

    # --- One job --------------------------------------------------------------------------

    def _job_folder(self, connection: sqlite3.Connection, job_id: int) -> Path | None:
        row = connection.execute("SELECT folder_path FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise ApiError("not_found", "This job is no longer here.", status=404)
        if row["folder_path"] is None:
            return None
        folder = full_path(self._folders.files_root, row["folder_path"])
        # The folder of a job is always two levels below "Jobs". Nothing higher may be deleted.
        if folder.parent.parent != self._folders.jobs or not folder.is_dir():
            return None
        return folder

    def job(self, job_id: int) -> JobDeletion:
        with self._db.reading() as connection:
            folder = self._job_folder(connection, job_id)
            questions = _count(
                connection,
                "SELECT COUNT(*) FROM chat_messages JOIN chats ON chats.id = chat_id "
                "WHERE role = 'user' AND job_id = ?",
                job_id,
            )
        names = (
            sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*")) if folder else []
        )
        return JobDeletion(
            folder=str(folder) if folder else None,
            files=names[:NAMES_SHOWN],
            more_files=max(len(names) - NAMES_SHOWN, 0),
            questions=questions,
        )

    def delete_job(self, job_id: int) -> None:
        """The files go first. If one is open in Word, everything stays as it was."""
        with self._db.reading() as connection:
            folder = self._job_folder(connection, job_id)
        if folder is not None:
            try:
                self._move_to_bin(folder)
            except OSError as error:
                log_event("job_files_not_deleted", job_id=job_id, error=error)
                text = "This job was not deleted, because one of its files is open. Close it first."
                raise ApiError("file_open", text, status=409, retryable=True) from None
        self._chats.stop(job_id)
        with self._db.writing() as connection:
            connection.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        log_event("job_deleted", job_id=job_id)
        self._events.publish("jobs")
        self._events.publish("batches")

    # --- Everything -----------------------------------------------------------------------

    def wipe(self, *, own_exchange: bool, companion: Companion | None = None) -> Wipe:
        return Wipe(
            folders=self._folders,
            move_to_bin=self._move_to_bin,
            # Without another laptop, the folder is a part of this app's own data.
            exchange=None if own_exchange else self._connection.exchange(),
            requests=self._requests(),
            companion=companion,
        )


def _count(connection: sqlite3.Connection, query: str, *values: int) -> int:
    return int(connection.execute(query, values).fetchone()[0])

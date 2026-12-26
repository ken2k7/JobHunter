"""Keeps Job Tracker.xlsx and the database the same (SPEC.md Sections 15.2 and 15.3).

SQLite is the real record. ``excel_snapshot`` holds what the file last contained, so a difference
shows which side changed. Dad's edits are always read before the file is written.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from openpyxl import Workbook
from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.documents.notes import MATCHES
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.excel.workbook import (
    DadsRow,
    DamagedTrackerError,
    TrackerBatch,
    TrackerContent,
    TrackerJob,
    TrackerStatus,
    open_tracker,
    read_rows,
    write_tracker,
    written,
)
from jobhelper.app.services.importing import StoredSummary
from jobhelper.app.services.jobs import Jobs
from jobhelper.app.services.settings import EXCEL_IS_NEWER, read_value, write_value
from jobhelper.app.services.statuses import NewStatus, Statuses, read_statuses
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now, utc_text
from jobhelper.shared.paths import batch_folder_name, unique_path, write_atomic

LOOK_SECONDS = 1.0
COMBINE = timedelta(seconds=2)
READ_EVERY = timedelta(seconds=10)
RETRY_AFTER = timedelta(seconds=30)
LONGEST_STATUS = 30
LONGEST_NOTE = 10_000
DIGEST = "excel_digest"  # What the file contains, as a setting in the database.

State = Literal["ready", "open", "failed"]


class ExcelInfo(BaseModel):
    state: State  # "open": Excel has the file open, so changes wait.
    new_statuses: list[str]  # Words that Dad typed as a status. He must confirm them.
    kept_copy: str | None  # The name of a damaged file that was put aside.


class _UnfinishedError(Exception):
    """Excel may still be writing the file."""


@dataclass(frozen=True)
class _Stamp:
    changed: int
    size: int


class Tracker:
    def __init__(
        self,
        db: Database,
        jobs: Jobs,
        statuses: Statuses,
        events: EventHub,
        path: Path,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._jobs = jobs
        self._statuses = statuses
        self._events = events
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._stamp: _Stamp | None = None  # The version of the file that was read or written.
        self._damaged: _Stamp | None = None
        self._changes = -1
        self._write_at: datetime | None = None
        self._read_at: datetime | None = None
        self._must_write = False
        self._unknown: dict[int, str] = {}  # New status words, by job.
        self._refused: set[str] = set()
        self._state: State = "ready"
        self._kept_copy: str | None = None
        self._may_be_too_new = True  # Asked once after each start.

    # --- What the interface needs -----------------------------------------------------------

    def info(self) -> ExcelInfo:
        words = {word.casefold(): word for word in self._unknown.values()}
        return ExcelInfo(
            state=self._state, new_statuses=sorted(words.values()), kept_copy=self._kept_copy
        )

    def answer(self, label: str, *, add: bool) -> ExcelInfo:
        """Dad says if a word that he typed in Excel is a new status."""
        if label not in self._unknown.values():
            raise ApiError("not_found", "This status is not in the Excel file.", status=404)
        if add:
            self._statuses.add(NewStatus(label=label))
        else:
            self._refused.add(label.casefold())
        with self._lock:
            self._stamp = None  # Read the same file again, now with the answer.
            self._read_at = None
        self.look()
        return self.info()

    def file(self) -> Path:
        if not self._path.exists():
            self.finish()
        if not self._path.exists():
            raise ApiError(
                "file_missing", "The Excel file has not been made yet.", status=404, retryable=True
            )
        return self._path

    # --- Looking every second ---------------------------------------------------------------

    def look(self) -> None:
        with self._lock:
            if self._is_too_new():
                return
            now = self._clock()
            if self._db.changes != self._changes:
                self._changes = self._db.changes
                self._write_at = self._write_at or now + COMBINE
            if self._read_at is None or now >= self._read_at:
                self._read_at = now + READ_EVERY
                self._guarded(self._read_edits)
            if self._write_at is not None and now >= self._write_at:
                self._write_at = None
                self._guarded(self._update)

    def finish(self) -> None:
        """Before the app closes, and before Dad opens the file. Does not wait for anything."""
        with self._lock:
            if not self._is_too_new():
                self._guarded(self._update)

    def _is_too_new(self) -> bool:
        """After a backup was restored, the file has numbers of jobs that are gone. New jobs would
        get the same numbers, and with them the wrong status. So a new file is made."""
        if not self._may_be_too_new:
            return False
        with self._db.reading() as connection:
            self._may_be_too_new = bool(read_value(connection, EXCEL_IS_NEWER))
        if not self._may_be_too_new:
            return False
        if self._path.exists():
            self._guarded(lambda: self._put_aside("before the backup"))
            if self._path.exists():  # Excel has it open. Look again later.
                return True
        with self._db.writing() as connection:
            write_value(connection, EXCEL_IS_NEWER, False)
        self._may_be_too_new = False
        return False

    def _guarded(self, step: Callable[[], None]) -> None:
        state: State = "ready"
        try:
            step()
        except _UnfinishedError:
            self._write_at = self._clock() + READ_EVERY
            return
        except PermissionError as error:
            state = "open" if self._is_open_in_excel(error) else "failed"
            log_event("excel_waits", state=state)
        except OSError as error:
            state = "failed"
            log_event("excel_not_saved", error=error)
        if state != "ready":
            self._write_at = self._clock() + RETRY_AFTER
        elif step == self._read_edits and self._state != "ready":
            return  # Reading works while Excel has the file open. Only a write can clear this.
        if state != self._state:
            self._state = state
            self._events.publish("excel")

    def _is_open_in_excel(self, error: PermissionError) -> bool:
        owner = self._path.with_name(f"~${self._path.name}")  # Excel makes it while it is open.
        return owner.exists() or getattr(error, "winerror", None) in (5, 32, 33)

    def _look_at_file(self) -> _Stamp | None:
        try:
            found = self._path.stat()
        except FileNotFoundError:
            return None
        return _Stamp(found.st_mtime_ns, found.st_size)

    # --- From Excel to the app --------------------------------------------------------------

    def _read_edits(self) -> None:
        stamp = self._look_at_file()
        if stamp is not None and stamp != self._stamp:
            self._read(stamp)
        elif stamp is None and self._write_at is None:
            # Excel removes the file for a moment while it saves, so wait before making a new one.
            self._must_write = True
            self._write_at = self._clock() + COMBINE

    def _read(self, stamp: _Stamp) -> Workbook | None:
        """``None`` if the file can't be used. Then it has been put aside, or it is tried again."""
        try:
            book = open_tracker(self._path.read_bytes())
            rows = read_rows(book)
        except DamagedTrackerError as error:
            # It can also be a file that Excel has not finished yet, so look at it twice.
            if self._damaged != stamp:
                self._damaged = stamp
                raise _UnfinishedError from error
            log_event("excel_damaged", reason=str(error))
            self._put_aside()
            return None
        self._damaged = None
        self._stamp = stamp
        self._take(rows)
        return book

    def _put_aside(self, why: str = "damaged") -> None:
        now = self._clock().astimezone()
        name = f"{self._path.stem} ({why} {now:%Y-%m-%d %H%M})"
        copy = unique_path(self._path.parent, name, self._path.suffix)
        self._path.rename(copy)
        self._kept_copy = copy.name
        self._stamp = self._damaged = None
        self._must_write = True
        self._write_at = self._clock()
        self._events.publish("excel")

    def _take(self, rows: dict[int, DadsRow]) -> None:
        """Compares each row with what the file contained before (Section 15.3)."""
        before = self.info().new_statuses
        self._unknown = {}
        is_changed = False
        with self._db.writing() as connection:
            labels = {s.id: s.label for s in read_statuses(connection)}
            offered = {
                s.label.casefold(): s.id for s in read_statuses(connection) if not s.is_archived
            }
            known = connection.execute(
                "SELECT jobs.id, status_id, jobs.note, status_label, excel_snapshot.note AS seen "
                "FROM jobs LEFT JOIN excel_snapshot ON excel_snapshot.job_id = jobs.id"
            ).fetchall()
            for job in known:
                row = rows.get(job["id"])
                if row is None:
                    self._must_write = True  # A deleted row comes back.
                    continue
                own = DadsRow(labels[job["status_id"]], written(job["note"]))
                # Without a record of the row, an empty cell must not delete a note.
                unseen = DadsRow(own.status, "")
                old = unseen if job["seen"] is None else DadsRow(job["status_label"], job["seen"])
                given: dict[str, Any] = {}
                status = self._new_status(connection, job, row, old, own, offered)
                if status is not None:
                    given["status_id"] = status
                if row.note != old.note and row.note != own.note:
                    given["note"] = _both(own.note, row.note) if own.note != old.note else row.note
                    given["note"] = given["note"][:LONGEST_NOTE]
                if given:
                    self._jobs.change_from_excel(connection, job["id"], given)
                    is_changed = True
                now_in_app = DadsRow(
                    labels[given.get("status_id", job["status_id"])],
                    written(given.get("note", job["note"])),
                )
                waits = job["id"] in self._unknown
                if (row.status != now_in_app.status and not waits) or row.note != now_in_app.note:
                    self._must_write = True
                seen = DadsRow(old.status if waits else row.status, row.note)
                if seen != old or job["seen"] is None:
                    _save_snapshot(connection, job["id"], seen, utc_text(self._clock()))
        self._refused.clear()
        if self._must_write:
            self._write_at = self._write_at or self._clock() + COMBINE
        if is_changed:
            self._events.publish("jobs")
        if self.info().new_statuses != before:
            self._events.publish("excel")

    def _new_status(
        self,
        connection: sqlite3.Connection,
        job: sqlite3.Row,
        row: DadsRow,
        old: DadsRow,
        own: DadsRow,
        offered: dict[str, str],
    ) -> str | None:
        """The status to take from Excel, if any. An empty cell is not a choice."""
        word = row.status.casefold()
        if not word or word in (old.status.casefold(), own.status.casefold()):
            return None
        status = offered.get(word)
        if status is None and len(word) <= LONGEST_STATUS and word not in self._refused:
            self._unknown[job["id"]] = row.status
            return None
        if status is None or own.status != old.status:
            self._jobs.refuse_from_excel(connection, job["id"], status or row.status)
            return None
        return status

    # --- From the app to Excel --------------------------------------------------------------

    def _update(self) -> None:
        """Reads first, then writes if the file would become different."""
        stamp = self._look_at_file()
        book = None
        if stamp is not None and (stamp != self._stamp or self._must_write or not self._is_same()):
            book = self._read(stamp)
        if stamp is not None and not self._must_write and self._is_same():
            return
        rows = read_rows(book) if book is not None else {}
        with self._db.reading() as connection:
            content = self._content(connection)
            # Numbers are never used twice. So a lower one that is gone was deleted in the app.
            last = connection.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jobs'")
            highest = next((row["seq"] for row in last), 0)
        digest = _digest(content)
        gone = {number for number in rows if number <= highest} - {job.id for job in content.jobs}
        content = replace(content, deleted=frozenset(gone))
        if book is None and not content.jobs and not content.batches:
            return  # Nothing to show yet.
        data = write_tracker(book, content)
        open_tracker(data)  # A file that can't be read must never replace a good one.
        if self._look_at_file() != (stamp if book is not None else None):
            self._write_at = self._clock() + COMBINE  # Dad has just saved it. Read that first.
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self._path, data)
        # First of all, remember what is in the file now. Without that, an old cell would look like
        # a change by Dad and undo what he does in the app next. Anything after this may fail.
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            for job in content.jobs:
                if job.id in self._unknown:
                    connection.execute(
                        "UPDATE excel_snapshot SET note = ?, exported_at = ? WHERE job_id = ?",
                        (written(job.note), now, job.id),
                    )
                else:
                    _save_snapshot(connection, job.id, DadsRow(job.status, written(job.note)), now)
            write_value(connection, DIGEST, digest)
        self._must_write = False
        self._stamp = self._look_at_file()
        log_event("excel_saved", jobs=len(content.jobs))

    def _is_same(self) -> bool:
        """The file already contains everything from the app."""
        with self._db.reading() as connection:
            return bool(read_value(connection, DIGEST) == _digest(self._content(connection)))

    def _content(self, connection: sqlite3.Connection) -> TrackerContent:
        statuses = read_statuses(connection)
        labels = {status.id: status.label for status in statuses}
        batches = {
            row["id"]: row
            for row in connection.execute("SELECT * FROM batches ORDER BY id").fetchall()
        }
        names = {
            number: batch_folder_name(date.fromisoformat(row["local_date"]), row["day_number"])
            for number, row in batches.items()
        }
        resumes = dict(
            connection.execute(
                "SELECT job_id, path FROM files WHERE kind = 'resume' ORDER BY version, id"
            ).fetchall()
        )
        rows = connection.execute("SELECT * FROM jobs ORDER BY id").fetchall()
        jobs = [
            TrackerJob(
                id=row["id"],
                company=row["company"],
                title=row["title"],
                location=row["location"] or "",
                match=MATCHES[row["fit_label"]],
                status=self._unknown.get(row["id"], labels[row["status_id"]]),
                note=row["note"],
                applied_on=_day(row["applied_on"]),
                follow_up_on=_day(row["follow_up_on"]),
                found_on=datetime.fromisoformat(row["created_at"]).astimezone().date(),
                posting_url=row["posting_url"],
                resume=resumes.get(row["id"]) if row["files_state"] == "ready" else None,
                batch=names[row["batch_id"]],
            )
            for row in rows
        ]
        return TrackerContent(
            jobs=jobs,
            batches=[
                _batch(row, names[number], [job.batch for job in jobs].count(names[number]))
                for number, row in batches.items()
                if row["imported_at"]
            ],
            statuses=[
                TrackerStatus(status.label, status.color, not status.is_archived)
                for status in statuses
            ],
        )


def _digest(content: TrackerContent) -> str:
    return hashlib.sha256(repr(content).encode()).hexdigest()


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _both(own: str, excel: str) -> str:
    if not own or not excel:
        return own or excel
    return f"In Job Helper:\n{own}\n\nIn Excel:\n{excel}"


def _batch(row: sqlite3.Row, name: str, selected: int) -> TrackerBatch:
    summary = StoredSummary.model_validate_json(row["summary_json"])
    failures = [f"{source.source}: {source.reason}" for source in summary.failed_sources]
    return TrackerBatch(
        day=date.fromisoformat(row["local_date"]),
        name=name,
        found=summary.counts.found,
        selected=selected,
        warnings=(*summary.warnings, *failures),
    )


def _save_snapshot(connection: sqlite3.Connection, job_id: int, row: DadsRow, now: str) -> None:
    connection.execute(
        "INSERT INTO excel_snapshot (job_id, status_label, note, exported_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (job_id) DO UPDATE SET status_label = excluded.status_label, "
        "note = excluded.note, exported_at = excluded.exported_at",
        (job_id, row.status, row.note, now),
    )

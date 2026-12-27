"""The folders and files that Dad uses (SPEC.md Sections 7.1, 7.3, 14 and 20).

The database is saved first, with ``files_state = 'pending'``. The files follow, and each step
can be repeated: a name is saved before the file is written, so a restart goes on with the same
name. A file that exists is never replaced, because Dad may have edited it.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.documents.changes import ResumeChange, letter_changes
from jobhelper.app.documents.notes import (
    NoteFacts,
    SummaryFacts,
    SummaryJob,
    make_batch_summary,
    make_notes,
)
from jobhelper.app.documents.word import WordError, WordProgram
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.documents import Documents, MadeResume
from jobhelper.app.services.records import (
    BatchRecord,
    JobRecord,
    add_warning,
    read_batch,
    read_job,
)
from jobhelper.app.services.resume_text import extract_text
from jobhelper.app.services.versions import (
    DocumentKind,
    MadeBy,
    ResumeState,
    Version,
    newest_version,
    one_version,
    save_letter,
    save_resume,
)
from jobhelper.shared.letters import letter_text
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CoverLetter, Fit, Verification, utc_now, utc_text
from jobhelper.shared.paths import (
    PATH_LIMIT,
    AppFolders,
    is_inside,
    job_folder_name,
    letter_file_stem,
    next_version_path,
    path_length,
    resume_file_stem,
    unique_path,
    write_atomic,
)

FileKind = Literal["resume", "cover_letter", "notes", "posting", "batch_summary"]
OpenKind = Literal["resume", "cover_letter", "notes", "folder"]
TRY_AGAIN_AFTER = timedelta(minutes=1)
# Letters kept free in a folder's path, so that the names inside it stay readable. In a very
# deep folder both sides share what is left.
ROOM_IN_BATCH = 100
ROOM_IN_JOB = 75


@dataclass(frozen=True)
class NewVersion:
    """What a change of a resume or a letter did."""

    kind: DocumentKind
    number: int
    changes: list[ResumeChange]  # Compared with the version before.
    file_name: str
    was_edited: bool  # Dad had changed the file before in Word himself. It is still there.
    put_back: bool  # Lines that an older version of Job Helper had left out are there again.
    unused: list[str] = field(default_factory=list)  # New words without a place in Dad's file.


class DoesNotFit(Exception):
    """The file would stay as it is, or lose Dad's own look. Then nothing is saved."""

    def __init__(self, words: list[str]) -> None:
        super().__init__("does_not_fit")
        self.words = words


class SavedFile(BaseModel):
    id: int
    kind: FileKind
    name: str
    exists: bool


class JobFolder(BaseModel):
    job_id: int
    title: str
    company: str
    name: str | None  # Empty until the folder is made.
    files: list[SavedFile]


class BatchFolder(BaseModel):
    batch_id: int
    name: str
    files: list[SavedFile]
    jobs: list[JobFolder]


class FileTree(BaseModel):
    batches: list[BatchFolder]  # The newest first.


def full_path(root: Path, saved: str) -> Path:
    """Paths are saved without the main folder, which can move, for example into OneDrive."""
    path = root.joinpath(*PurePosixPath(saved).parts)
    if not is_inside(path, root):
        raise ValueError("A saved path is outside the folder for Dad's files")
    return path


def newest_file(
    connection: sqlite3.Connection,
    kind: FileKind,
    *,
    job_id: int | None = None,
    batch_id: int | None = None,
) -> sqlite3.Row | None:
    """The file of a job, or of a search as a whole."""
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM files WHERE kind = ? AND (job_id = ? OR (job_id IS NULL AND batch_id = ?)) "
        "ORDER BY version DESC, id DESC",
        (kind, job_id, batch_id),
    ).fetchone()
    return row


class Files:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        documents: Documents,
        events: EventHub,
        folders: AppFolders,
        word: WordProgram,
        open_path: Callable[[Path], None],
        show_in_folder: Callable[[Path], None],
        space_needed_mb: Callable[[], int],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._documents = documents
        self._events = events
        self._folders = folders
        self._word = word
        self._open_path = open_path
        self._show_in_folder = show_in_folder
        self._space_needed_mb = space_needed_mb
        self._clock = clock
        self._lock = threading.Lock()
        self._next_try: datetime | None = None
        self._is_first_time = True

    @property
    def root(self) -> Path:
        return self._folders.files_root

    # --- Creating -------------------------------------------------------------------------

    def look(self) -> None:
        """Called every few seconds. Finishes what an earlier attempt or start left open."""
        if self._next_try is None or self._clock() >= self._next_try:
            if self._space_needed_mb():  # The jobs keep waiting for their files.
                self._next_try = self._clock() + TRY_AGAIN_AFTER
                return
            self.make_waiting()

    def make_waiting(self) -> None:
        """Creates the files of every job that still waits for them."""
        with self._lock:
            # A job that failed for another reason than the disk is tried once at each start.
            wanted = "('pending', 'failed')" if self._is_first_time else "('pending')"
            self._is_first_time = False
            self._next_try = None
            with self._db.reading() as connection:
                waiting = connection.execute(
                    f"SELECT id FROM jobs WHERE files_state IN {wanted} "  # noqa: S608
                    "ORDER BY batch_id, position"
                ).fetchall()
            for row in waiting:
                self._try(row["id"])
                self._events.publish("jobs")
            summaries = self._make_summaries()
            self._remember_older()
        if waiting or summaries:
            self._events.publish("batches")  # A correction adds a message to the search.

    def _try(self, job_id: int) -> None:
        state = "ready"
        try:
            self._make(job_id)
        except OSError as error:  # The disk is full, or the folder is not there just now.
            log_event("files_not_written", job_id=job_id, error=error)
            state = "pending"
            self._next_try = self._clock() + TRY_AGAIN_AFTER
        except Exception as error:  # One bad job must not stop the others.
            log_event("files_failed", job_id=job_id, error=error)
            state = "failed"
        # ``updated_at`` stays. It is about Dad's own changes.
        with self._db.writing() as connection:
            connection.execute("UPDATE jobs SET files_state = ? WHERE id = ?", (state, job_id))

    def _make(self, job_id: int) -> None:
        with self._db.reading() as connection:
            job = read_job(connection, job_id)
        contact = self._contacts.require()
        folder = self._job_folder(job)
        if self._is_missing(job, "resume"):
            made = self._documents.resume(job, job.state)
            if job.resume_version is None:
                with self._db.writing() as connection:
                    save_resume(connection, job.id, made.state, made.changes, "search", self._now())
                    for text in made.warnings:
                        add_warning(connection, job.batch.id, text)
            stem = resume_file_stem(contact.full_name, job.company)
            self._write(job, folder, "resume", stem, ".docx", made.data)
        self._make_letter(job, folder, contact.full_name)
        if self._is_missing(job, "notes"):
            self._write(job, folder, "notes", "Notes", ".docx", self._notes(job_id))
        if self._is_missing(job, "posting"):
            self._write(job, folder, "posting", "Posting", ".txt", _posting(job))

    def _make_letter(self, job: JobRecord, folder: Path, name: str) -> None:
        """The letter that came with the search. It is checked again, like the resume."""
        letter = job.letter
        if letter is not None and job.letter_version is None:
            letter = self._documents.rules(job, job.work_authorization).rechecked(letter)
            with self._db.writing() as connection:
                if letter is None:
                    connection.execute("UPDATE jobs SET letter_json = NULL WHERE id = ?", (job.id,))
                    add_warning(
                        connection,
                        job.batch.id,
                        f"There is no cover letter for {job.company} yet. "
                        "Open the job and ask for one.",
                    )
                else:
                    save_letter(connection, job.id, letter, [], "search", self._now())
        if letter is not None and self._is_missing(job, "cover_letter"):
            stem = letter_file_stem(name, job.company)
            data = self._documents.letter(job, letter)
            self._write(job, folder, "cover_letter", stem, ".docx", data)

    def _remember_older(self) -> None:
        """Jobs from before there were versions get their list of changes. No file is touched."""
        if self._contacts.read() is None:
            return
        with self._db.reading() as connection:
            rows = connection.execute(
                "SELECT id FROM jobs WHERE files_state = 'ready' AND id NOT IN "
                "(SELECT job_id FROM document_versions WHERE kind = 'resume') ORDER BY id DESC"
            ).fetchall()
        for row in rows:
            changes: list[ResumeChange] = []
            try:
                with self._db.reading() as connection:
                    job = read_job(connection, row["id"])
                changes = self._documents.older_changes(job, self._current(job.id, "resume"))
            except Exception as error:  # The resume itself is fine. Only this list is missing.
                log_event("older_changes_failed", job_id=row["id"], error=error)
                try:
                    with self._db.reading() as connection:
                        job = read_job(connection, row["id"])
                except ValueError:
                    continue
            with self._db.writing() as connection:
                number = save_resume(connection, job.id, job.state, changes, "older", self._now())
                connection.execute(
                    "UPDATE files SET document_version = ? WHERE job_id = ? AND kind = 'resume'",
                    (number, job.id),
                )
        if rows:
            log_event("older_resumes_read", number=len(rows))
            self._events.publish("jobs")

    def _current(self, job_id: int, kind: DocumentKind) -> bytes | None:
        """The newest file as it is on the disk now."""
        with self._db.reading() as connection:
            row = newest_file(connection, kind, job_id=job_id)
        try:
            return full_path(self.root, row["path"]).read_bytes() if row else None
        except OSError:  # Moved, or just open in Word.
            return None

    def _now(self) -> str:
        return utc_text(self._clock())

    def _notes(self, job_id: int) -> bytes:
        with self._db.reading() as connection:
            job = read_job(connection, job_id)
        facts = NoteFacts(
            company=job.company,
            title=job.title,
            location=job.location,
            posting_url=job.posting_url,
            apply_url=job.apply_url,
            verification=job.verification,
            fit=job.fit,
            notes=job.notes,
            changes=job.resume_version.changes if job.resume_version else [],
        )
        return make_notes(facts, self._clock())

    def _make_summaries(self) -> int:
        """Last, because the truth checks of the jobs can add a message to it."""
        with self._db.reading() as connection:
            rows = connection.execute(
                "SELECT id FROM batches WHERE id IN (SELECT batch_id FROM jobs) "
                "AND id NOT IN (SELECT batch_id FROM jobs WHERE files_state = 'pending') "
                "AND id NOT IN (SELECT batch_id FROM files WHERE kind = 'batch_summary')"
            ).fetchall()
        for row in rows:
            try:
                self._make_summary(row["id"])
            except OSError as error:
                log_event("summary_not_written", batch_id=row["id"], error=error)
                self._next_try = self._clock() + TRY_AGAIN_AFTER
                with self._db.writing() as connection:
                    connection.execute(
                        "DELETE FROM files WHERE batch_id = ? AND kind = 'batch_summary'",
                        (row["id"],),
                    )
        return len(rows)

    def _summary(self, batch_id: int) -> bytes:
        with self._db.reading() as connection:
            facts = _summary_facts(connection, read_batch(connection, batch_id))
        return make_batch_summary(facts, self._clock())

    def _make_summary(self, batch_id: int) -> None:
        with self._db.reading() as connection:
            batch = read_batch(connection, batch_id)
        data = self._summary(batch_id)
        self._write(
            batch, self._batch_folder(batch), "batch_summary", "Batch summary", ".docx", data
        )

    # --- New versions ---------------------------------------------------------------------

    def ready_job(self, job_id: int) -> JobRecord:
        """A job whose files are there, so that it can be changed."""
        with self._db.reading() as connection:
            job = read_job(connection, job_id)
        if job.resume_version is None:
            raise ApiError(
                "files_not_ready",
                "The files for this job have not been made yet.",
                status=409,
                retryable=True,
            )
        return job

    def complete_state(self, job: JobRecord) -> ResumeState:
        """The resume to start a change from. Nothing is missing that Dad did not want out."""
        return self._documents.checked(job, job.state)[0]

    def change_resume(
        self, job_id: int, state: ResumeState, made_by: MadeBy, based_on: int | None = None
    ) -> NewVersion:
        """``based_on`` is the version that ``state`` was made from. It must be the newest."""
        with self._lock:
            job = self.ready_job(job_id)
            _still_newest(job.resume_version, based_on)
            before = self.complete_state(job)
            made = self._documents.resume(job, state)
            step = self._documents.step(job, before, state, made)
            if not step.changes:
                raise DoesNotFit(step.unused)
            put_back = is_older(job) and before != job.state
            if is_older(job):  # So that "Undo" goes back to a complete resume.
                whole = self._documents.resume(job, before)
                with self._db.writing() as connection:
                    save_resume(
                        connection, job.id, whole.state, whole.changes, "asked", self._now()
                    )
            new = self._add_resume(job, made, made_by, step.changes, put_back)
            return replace(new, unused=step.unused)

    def put_everything_back(self, job_id: int) -> NewVersion:
        """Every line of Dad's own resume is there again. The better wording stays."""
        with self._lock:
            job = self.ready_job(job_id)
            made = self._documents.resume(job, replace(job.state, left_out=[]))
            back = [change for change in made.changes if change.kind == "added"]
            return self._add_resume(job, made, "asked", back, put_back=True)

    def _add_resume(
        self,
        job: JobRecord,
        made: MadeResume,
        made_by: MadeBy,
        changes: list[ResumeChange],
        put_back: bool = False,
        same_as: int | None = None,
    ) -> NewVersion:
        def save(connection: sqlite3.Connection) -> int:
            return save_resume(
                connection, job.id, made.state, made.changes, made_by, self._now(), same_as
            )

        stem = resume_file_stem(self._contacts.require().full_name, job.company)
        number, path, was_edited = self._write_next(job, "resume", stem, made.data, save)
        self._refresh_notes(job)
        self._events.publish("jobs")
        return NewVersion("resume", number, changes, path.name, was_edited, put_back)

    def change_letter(
        self, job_id: int, letter: CoverLetter, made_by: MadeBy, based_on: int | None = None
    ) -> NewVersion:
        with self._lock:
            job = self.ready_job(job_id)
            _still_newest(job.letter_version, based_on)
            return self._add_letter(job, letter, made_by)

    def _add_letter(
        self, job: JobRecord, letter: CoverLetter, made_by: MadeBy, same_as: int | None = None
    ) -> NewVersion:
        old = letter_text(job.letter) if job.letter and job.letter_version else None
        changes = letter_changes(old, letter_text(letter)) if old is not None else []

        def save(connection: sqlite3.Connection) -> int:
            return save_letter(connection, job.id, letter, changes, made_by, self._now(), same_as)

        stem = letter_file_stem(self._contacts.require().full_name, job.company)
        data = self._documents.letter(job, letter)
        number, path, was_edited = self._write_next(job, "cover_letter", stem, data, save)
        self._events.publish("jobs")
        return NewVersion("cover_letter", number, changes, path.name, was_edited, put_back=False)

    def undo(self, job_id: int, kind: DocumentKind, number: int) -> NewVersion:
        """Takes back what version ``number`` changed, if nothing was changed after it."""
        with self._lock:
            job = self.ready_job(job_id)
            with self._db.reading() as connection:
                newest = newest_version(connection, job_id, kind)
                before = one_version(connection, job_id, kind, number - 1)
            if newest is None or newest.shows != number or before is None:
                raise _changed_since()
            if kind == "cover_letter":
                return self._add_letter(job, before.letter(), "undo", before.shows)
            made = self._documents.resume(job, before.resume())
            changes = self._documents.step(job, job.state, before.resume(), made).changes
            return self._add_resume(job, made, "undo", changes, same_as=before.shows)

    def _write_next(
        self,
        job: JobRecord,
        kind: DocumentKind,
        stem: str,
        data: bytes,
        save: Callable[[sqlite3.Connection], int],
    ) -> tuple[int, Path, bool]:
        """A file beside the one before, which stays. Both are saved, or nothing is."""
        with self._db.reading() as connection:
            row = newest_file(connection, kind, job_id=job.id)
        old = full_path(self.root, row["path"]) if row else None
        is_there = old is not None and old.exists()
        was_edited = is_there and self._is_edited(job.id, kind)
        try:
            if old is None or row is None:
                path, name_number = unique_path(self._job_folder(job), stem, ".docx"), 1
            elif is_there:
                path, name_number = next_version_path(old)
            else:
                path, name_number = old, row["version"]
                path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(path, data)
        except OSError as error:
            log_event("file_not_written", kind=kind, job_id=job.id, error=error)
            raise _not_saved() from error
        try:
            with self._db.writing() as connection:
                number = save(connection)
                if row is not None and not is_there:
                    connection.execute(
                        "UPDATE files SET sha256 = ?, document_version = ? WHERE id = ?",
                        (_digest(data), number, row["id"]),
                    )
                else:
                    connection.execute(
                        "INSERT INTO files (batch_id, job_id, kind, path, sha256, version, "
                        "document_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            job.batch.id,
                            job.id,
                            kind,
                            self._saved_path(path),
                            _digest(data),
                            name_number,
                            number,
                            self._now(),
                        ),
                    )
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return number, path, was_edited

    # --- What the files say now (Section 18.2) --------------------------------------------

    def words(self, job: JobRecord, kind: DocumentKind) -> str:
        """The text of the newest file exactly as it is on the disk, also when Dad edited it."""
        data = self._current(job.id, kind)
        try:
            return extract_text("file.docx", data) if data else ""
        except ApiError:
            return ""

    def own_edits(self, job: JobRecord, kind: DocumentKind) -> list[ResumeChange]:
        """The words that Dad has changed in Word himself since the file was made."""
        version = job.resume_version if kind == "resume" else job.letter_version
        data = self._current(job.id, kind)
        if version is None or data is None or not self._is_edited(job.id, kind):
            return []
        try:
            if kind == "resume":
                if is_older(job):
                    return []  # An older version of Job Helper made it in its own way.
                found = self._documents.edits(job, data)
            elif job.letter is not None:
                made = extract_text("file.docx", self._documents.letter(job, job.letter))
                found = letter_changes(made, extract_text("file.docx", data))
            else:
                found = []
        except Exception as error:  # The change itself is more important.
            log_event("own_edits_not_read", job_id=job.id, error=error)
            return []
        return [
            change for change in found if change.kind not in ("moved", "reordered", "look", "gap")
        ]

    def _is_edited(self, job_id: int, kind: FileKind) -> bool:
        with self._db.reading() as connection:
            row = newest_file(connection, kind, job_id=job_id)
        try:
            return row is not None and (
                _digest(full_path(self.root, row["path"]).read_bytes()) != row["sha256"]
            )
        except OSError:
            return True  # Open in Word just now, so he may be changing it.

    def _refresh_notes(self, job: JobRecord) -> None:
        """The notes list the changes too. Notes that Dad has written in stay as they are."""
        with self._db.reading() as connection:
            row = newest_file(connection, "notes", job_id=job.id)
        if row is None or self._is_edited(job.id, "notes"):
            return
        try:
            data = self._notes(job.id)
            write_atomic(full_path(self.root, row["path"]), data)
        except OSError as error:  # Open in Word, for example. The app shows the changes as well.
            log_event("notes_not_refreshed", job_id=job.id, error=error)
            return
        with self._db.writing() as connection:
            connection.execute(
                "UPDATE files SET sha256 = ? WHERE id = ?", (_digest(data), row["id"])
            )

    # --- Folders and names ----------------------------------------------------------------

    def _batch_folder(self, batch: BatchRecord) -> Path:
        return self._folder(
            "batches",
            batch.id,
            batch.folder_path,
            lambda: _new_folder(self._folders.jobs, batch.name, ROOM_IN_BATCH),
        )

    def _job_folder(self, job: JobRecord) -> Path:
        batch = self._batch_folder(job.batch)
        name = job_folder_name(job.position, job.company, job.title)
        return self._folder(
            "jobs", job.id, job.folder_path, lambda: _new_folder(batch, name, ROOM_IN_JOB)
        )

    def _folder(
        self,
        table: Literal["batches", "jobs"],
        row_id: int,
        saved: str | None,
        choose: Callable[[], Path],
    ) -> Path:
        if saved is not None:
            path = full_path(self.root, saved)
        else:
            path = choose()
            with self._db.writing() as connection:
                connection.execute(
                    f"UPDATE {table} SET folder_path = ? WHERE id = ?",  # noqa: S608
                    (self._saved_path(path), row_id),
                )
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _saved_path(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _is_missing(self, job: JobRecord, kind: FileKind) -> bool:
        with self._db.reading() as connection:
            row = newest_file(connection, kind, job_id=job.id)
        return row is None or not full_path(self.root, row["path"]).exists()

    def _write(
        self,
        owner: JobRecord | BatchRecord,
        folder: Path,
        kind: FileKind,
        stem: str,
        suffix: str,
        data: bytes,
    ) -> None:
        """Only for a file that is missing."""
        digest = _digest(data)
        job_id, batch = (owner.id, owner.batch) if isinstance(owner, JobRecord) else (None, owner)
        with self._db.writing() as connection:
            row = newest_file(connection, kind, job_id=job_id, batch_id=batch.id)
            shown = None
            if job_id is not None and kind in ("resume", "cover_letter"):
                shown = newest_version(connection, job_id, kind)
            number = shown.number if shown else None
            if row is None:
                path = unique_path(folder, stem, suffix)
                connection.execute(
                    "INSERT INTO files (batch_id, job_id, kind, path, sha256, "
                    "document_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        batch.id,
                        job_id,
                        kind,
                        self._saved_path(path),
                        digest,
                        number,
                        utc_text(self._clock()),
                    ),
                )
            else:
                path = full_path(self.root, row["path"])
                connection.execute(
                    "UPDATE files SET sha256 = ?, document_version = ? WHERE id = ?",
                    (digest, number, row["id"]),
                )
        write_atomic(path, data)

    # --- The folder view and files that are gone (Section 17.6) ----------------------------

    def tree(self) -> FileTree:
        with self._db.reading() as connection:
            files = connection.execute("SELECT * FROM files ORDER BY id").fetchall()
            jobs = connection.execute(
                "SELECT id, batch_id, title, company, folder_path FROM jobs ORDER BY position"
            ).fetchall()
            batches = connection.execute("SELECT id FROM batches ORDER BY id DESC").fetchall()
            known = [read_batch(connection, row["id"]) for row in batches]

        def saved(job_id: int | None, batch_id: int) -> list[SavedFile]:
            found = []
            for row in files:
                if (row["job_id"], row["batch_id"]) == (job_id, batch_id):
                    path = full_path(self.root, row["path"])
                    found.append(
                        SavedFile(
                            id=row["id"], kind=row["kind"], name=path.name, exists=path.exists()
                        )
                    )
            return found

        return FileTree(
            batches=[
                BatchFolder(
                    batch_id=batch.id,
                    name=_last_name(batch.folder_path) or batch.name,
                    files=saved(None, batch.id),
                    jobs=[
                        JobFolder(
                            job_id=job["id"],
                            title=job["title"],
                            company=job["company"],
                            name=_last_name(job["folder_path"]),
                            files=saved(job["id"], batch.id),
                        )
                        for job in jobs
                        if job["batch_id"] == batch.id
                    ],
                )
                for batch in known
            ]
        )

    def _known_file(self, file_id: int) -> sqlite3.Row:
        with self._db.reading() as connection:
            row: sqlite3.Row | None = connection.execute(
                "SELECT * FROM files WHERE id = ?", (file_id,)
            ).fetchone()
        if row is None:
            raise ApiError("not_found", "Job Helper doesn't know this file.", status=404)
        return row

    def open_file(self, file_id: int, *, in_folder: bool) -> None:
        path = full_path(self.root, self._known_file(file_id)["path"])
        if not path.exists():
            raise ApiError("file_missing", "This file was moved or deleted.", status=404)
        self.show(path, in_folder=in_folder)

    def create_again(self, file_id: int) -> None:
        """Puts a missing file back. A file that Dad has edited stays, and a new one gets " v2"."""
        with self._lock:
            row = self._known_file(file_id)
            path = full_path(self.root, row["path"])
            try:
                is_edited = path.exists()
                if is_edited and _digest(path.read_bytes()) == row["sha256"]:
                    return
                data, document_version = self._data_for(row)
                path.parent.mkdir(parents=True, exist_ok=True)
                version = row["version"]
                if is_edited:
                    path, version = next_version_path(path)
                values = (_digest(data), document_version)
                with self._db.writing() as connection:
                    if is_edited:
                        connection.execute(
                            "INSERT INTO files (sha256, document_version, batch_id, job_id, "
                            "kind, path, version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                *values,
                                row["batch_id"],
                                row["job_id"],
                                row["kind"],
                                self._saved_path(path),
                                version,
                                self._now(),
                            ),
                        )
                    else:
                        connection.execute(
                            "UPDATE files SET sha256 = ?, document_version = ? WHERE id = ?",
                            (*values, file_id),
                        )
                write_atomic(path, data)
            except OSError as error:
                log_event("file_not_created_again", kind=row["kind"], error=error)
                raise _not_saved() from error
        self._events.publish("jobs")

    def _data_for(self, row: sqlite3.Row) -> tuple[bytes, int | None]:
        """The words of a file, and the version of the resume or the letter that it shows."""
        if row["kind"] == "batch_summary":
            return self._summary(row["batch_id"]), None
        if row["kind"] == "notes":
            return self._notes(row["job_id"]), None
        with self._db.reading() as connection:
            job = read_job(connection, row["job_id"])
            if row["kind"] == "posting":
                return _posting(job), None
            newest = job.resume_version if row["kind"] == "resume" else job.letter_version
            number = row["document_version"]
            shown = one_version(connection, job.id, row["kind"], number) if number else newest
        shown = shown or newest
        if row["kind"] == "cover_letter":
            letter = shown.letter() if shown else job.letter
            if letter is None:
                raise ApiError("not_found", "There is no cover letter yet.", status=404)
            return self._documents.letter(job, letter), shown.number if shown else None
        made = self._documents.resume(job, shown.resume() if shown else job.state)
        if shown is None or shown.made_by != "older":
            return made.data, shown.number if shown else None
        # An older version of Job Helper may have left out lines. The new file has them all.
        with self._db.writing() as connection:
            number = save_resume(connection, job.id, made.state, made.changes, "asked", self._now())
        return made.data, number

    # --- Opening --------------------------------------------------------------------------

    def open(self, job_id: int, what: OpenKind) -> None:
        self.show(self._find(job_id, what))

    def open_pdf(self, job_id: int, what: DocumentKind) -> None:
        """Makes a PDF beside the file, unless there is one of the same file already."""
        document = self._find(job_id, what)
        if not self._word.is_installed():
            raise ApiError("no_word", "This needs Microsoft Word on this laptop.", status=409)
        try:
            pdf = _pdf_of(document)
            if pdf is None:
                pdf = unique_path(document.parent, document.stem, ".pdf")
                with TemporaryDirectory(prefix="jobhelper-", ignore_cleanup_errors=True) as folder:
                    # A copy, because Dad may have the resume open.
                    copy, made = Path(folder) / "copy.docx", Path(folder) / "copy.pdf"
                    shutil.copyfile(document, copy)
                    self._word.save_pdf(copy, made)
                    write_atomic(pdf, made.read_bytes())
        except (WordError, OSError) as error:
            log_event("pdf_failed", job_id=job_id, error=error)
            raise ApiError(
                "pdf_failed",
                "The PDF could not be made. You can open the file in Word and use Save As.",
                status=500,
                retryable=True,
            ) from error
        self.show(pdf)

    def _find(self, job_id: int, what: OpenKind) -> Path:
        with self._db.reading() as connection:
            job = connection.execute(
                "SELECT folder_path, files_state FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if job is None:
                raise ApiError("not_found", "This job doesn't exist any more.", status=404)
            if what == "folder":
                saved = job["folder_path"]
            else:
                file = newest_file(connection, what, job_id=job_id)
                saved = file["path"] if file else None
        path = full_path(self.root, saved) if saved else None
        if path is not None and path.exists():
            return path
        if job["files_state"] == "failed":
            raise ApiError(
                "files_failed",
                "The files for this job could not be made. "
                "Job Helper tries again the next time it starts.",
                status=409,
            )
        if path is None or job["files_state"] == "pending":
            raise ApiError(
                "files_not_ready",
                "The files for this job have not been made yet.",
                status=409,
                retryable=True,
            )
        raise ApiError(
            "file_missing",
            f"This {'folder' if what == 'folder' else 'file'} was moved or deleted.",
            status=404,
        )

    def show(self, path: Path, *, in_folder: bool = False) -> None:
        try:
            (self._show_in_folder if in_folder else self._open_path)(path)
        except (OSError, subprocess.SubprocessError) as error:
            log_event("file_not_opened", error=error)
            raise ApiError(
                "not_opened",
                'This could not be opened. "Show folder" shows you where the file is.',
                status=500,
            ) from error


def is_older(job: JobRecord) -> bool:
    """Whether the resume is from a version of Job Helper that left lines out."""
    return job.resume_version is not None and job.resume_version.made_by == "older"


def _still_newest(version: Version | None, based_on: int | None) -> None:
    """Writing new words takes a minute. Another change must not get lost by it."""
    if based_on is not None and (version is None or version.number != based_on):
        raise _changed_since()


def _changed_since() -> ApiError:
    return ApiError(
        "changed",
        "This was changed again since then. Ask in the chat for what you want.",
        status=409,
    )


def _not_saved() -> ApiError:
    return ApiError(
        "not_saved",
        "This file could not be saved. Check that the disk is not full.",
        status=500,
        retryable=True,
    )


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _last_name(saved: str | None) -> str | None:
    return PurePosixPath(saved).name if saved else None


def _new_folder(parent: Path, name: str, room: int) -> Path:
    left = PATH_LIMIT - path_length(parent)
    return unique_path(parent, name, reserve=min(room, left // 2))


def _summary_facts(connection: sqlite3.Connection, batch: BatchRecord) -> SummaryFacts:
    rows = connection.execute(
        "SELECT * FROM jobs WHERE batch_id = ? ORDER BY position", (batch.id,)
    ).fetchall()
    return SummaryFacts(
        title=batch.name,
        asked_at=batch.asked_at,
        instructions=batch.instructions,
        summary=batch.summary.summary,
        jobs=[
            SummaryJob(
                position=row["position"],
                company=row["company"],
                title=row["title"],
                location=row["location"],
                posting_url=row["posting_url"],
                fit=Fit.model_validate_json(row["fit_json"]),
                verification=Verification.model_validate_json(row["verification_json"]),
            )
            for row in rows
        ],
        failed_sources=batch.summary.failed_sources,
        warnings=batch.summary.warnings,
    )


def _posting(job: JobRecord) -> bytes:
    """The saved text of the posting, as plain text for Notepad."""
    place = ", ".join(part for part in (job.company, job.location) if part)
    text = "\n".join([job.title, place, job.posting_url, "", job.description_text, ""])
    return "\r\n".join(text.splitlines()).encode("utf-8", "replace") + b"\r\n"


def _pdf_of(document: Path) -> Path | None:
    """A PDF beside the resume that is not older than the resume."""
    changed = document.stat().st_mtime
    found = [
        path
        for path in document.parent.iterdir()
        if path.suffix.lower() == ".pdf"
        and path.stem.startswith(document.stem)
        and path.stat().st_mtime >= changed
    ]
    return max(found, key=lambda path: path.stat().st_mtime, default=None)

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
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, TypeAdapter

from jobhelper.app.db.store import Database
from jobhelper.app.documents.changes import ResumeChange, resume_changes
from jobhelper.app.documents.notes import (
    NoteFacts,
    SummaryFacts,
    SummaryJob,
    make_batch_summary,
    make_notes,
)
from jobhelper.app.documents.own_layout import LayoutError, OwnLayout
from jobhelper.app.documents.resume import MOST_PAGES, make_resume, shorter
from jobhelper.app.documents.word import WordError, WordProgram
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.importing import StoredSummary
from jobhelper.app.services.layout import Layouts
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    ChangeReason,
    ContactDetails,
    Fit,
    JobNotes,
    Profile,
    TailoredResume,
    Verification,
    utc_now,
    utc_text,
)
from jobhelper.shared.paths import (
    PATH_LIMIT,
    AppFolders,
    batch_folder_name,
    is_inside,
    job_folder_name,
    next_version_path,
    path_length,
    resume_file_stem,
    unique_path,
    write_atomic,
)
from jobhelper.shared.truth import recheck_resume

FileKind = Literal["resume", "notes", "posting", "batch_summary"]
TRY_AGAIN_AFTER = timedelta(minutes=1)
# Letters kept free in a folder's path, so that the names inside it stay readable. In a very
# deep folder both sides share what is left.
ROOM_IN_BATCH = 100
ROOM_IN_JOB = 75
_REASONS = TypeAdapter(list[ChangeReason])


@dataclass(frozen=True)
class _Batch:
    id: int
    name: str
    folder_path: str | None
    asked_at: datetime
    instructions: str
    summary: StoredSummary


@dataclass(frozen=True)
class _Job:
    id: int
    batch: _Batch
    position: int
    company: str
    title: str
    location: str | None
    posting_url: str
    apply_url: str | None
    description_text: str
    folder_path: str | None
    verification: Verification
    fit: Fit
    notes: JobNotes
    resume: TailoredResume
    reasons: list[ChangeReason]
    profile: Profile  # The one that was approved when the search started.
    profile_file: str | None  # Dad's file that this profile was read from.

    @property
    def asked_on(self) -> date:
        """The worker counted from a later day. So a check here can't ask for fewer points."""
        return self.batch.asked_at.date()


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


def changes_of(connection: sqlite3.Connection, job_id: int) -> list[ResumeChange]:
    """The same list for the screen and for Notes.docx."""
    job = _read_job(connection, job_id)
    return resume_changes(job.resume, job.profile, job.asked_on, job.reasons)


class Files:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        layouts: Layouts,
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
        self._layouts = layouts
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
            job = _read_job(connection, job_id)
        contact = self._contacts.require()
        resume = self._checked(job, contact)
        folder = self._job_folder(job)
        if self._is_missing(job, "resume"):
            data = self._resume(job, resume, contact)
            stem = resume_file_stem(contact.full_name, job.company)
            self._write(job, folder, "resume", stem, ".docx", data)
        if self._is_missing(job, "notes"):
            self._write(job, folder, "notes", "Notes", ".docx", self._notes(job_id))
        if self._is_missing(job, "posting"):
            self._write(job, folder, "posting", "Posting", ".txt", _posting(job))

    def _notes(self, job_id: int) -> bytes:
        with self._db.reading() as connection:
            job = _read_job(connection, job_id)  # The resume can be shorter now.
        facts = NoteFacts(
            company=job.company,
            title=job.title,
            location=job.location,
            posting_url=job.posting_url,
            apply_url=job.apply_url,
            verification=job.verification,
            fit=job.fit,
            notes=job.notes,
            changes=resume_changes(job.resume, job.profile, job.asked_on, job.reasons),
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
            facts = _summary_facts(connection, _read_batch(connection, batch_id))
        return make_batch_summary(facts, self._clock())

    def _make_summary(self, batch_id: int) -> None:
        with self._db.reading() as connection:
            batch = _read_batch(connection, batch_id)
        data = self._summary(batch_id)
        self._write(
            batch, self._batch_folder(batch), "batch_summary", "Batch summary", ".docx", data
        )

    def _checked(self, job: _Job, contact: ContactDetails) -> TailoredResume:
        """The truth checks run here again before anything is written (Section 14.2)."""
        resume, problems = recheck_resume(job.resume, job.profile, contact, job.asked_on)
        if resume != job.resume:
            checks = "+".join(sorted({problem.check for problem in problems}))
            log_event("resume_corrected_here", job_id=job.id, checks=checks)
            with self._db.writing() as connection:
                _save_resume(connection, job.id, resume)
                _add_warning(
                    connection,
                    job.batch.id,
                    f"This laptop checked the resume for {job.company} again and put your own "
                    "words back where the new ones said too much.",
                )
        return resume

    def _resume(self, job: _Job, resume: TailoredResume, contact: ContactDetails) -> bytes:
        """In Dad's own layout if his Word file allows it, else in the one of Job Helper."""
        made = self._in_own_layout(job, resume) or self._short_enough(
            job,
            resume,
            lambda version: (make_resume(version, job.profile, contact, self._clock()), version),
        )
        data, written = made
        if written != job.resume:
            # The list of changes and the notes must say what is really in the file.
            with self._db.writing() as connection:
                _save_resume(connection, job.id, written)
        return data

    def _in_own_layout(
        self, job: _Job, resume: TailoredResume
    ) -> tuple[bytes, TailoredResume] | None:
        try:
            layout = self._layouts.find(job.profile, job.profile_file)
        except LayoutError as error:
            if any(problem.kind != "not_word" for problem in error.problems):
                self._warn(
                    job,
                    "New resumes have the look of Job Helper, not of your own file. "
                    "My profile says why.",
                )
            return None
        if layout is None:
            return None
        try:
            return self._short_enough(
                job, resume, lambda version: layout.make(version, self._clock()), layout
            )
        except OSError:
            raise  # The disk is full, for example. This is tried again later.
        except Exception as error:  # Word files can be strange, and Dad still needs a resume.
            log_event("own_layout_failed", job_id=job.id, error=error)
            self._warn(
                job,
                f"The new words for {job.company} did not fit into your own file. "
                "So this resume has the look of Job Helper.",
            )
            return None

    def _warn(self, job: _Job, text: str) -> None:
        with self._db.writing() as connection:
            _add_warning(connection, job.batch.id, text)

    def _short_enough(
        self,
        job: _Job,
        resume: TailoredResume,
        write: Callable[[TailoredResume], tuple[bytes, TailoredResume]],
        layout: OwnLayout | None = None,
    ) -> tuple[bytes, TailoredResume]:
        """Two pages at most, or as many as Dad's own resume has. Older points go first."""
        whole = write(resume)
        if not self._word.is_installed():
            return whole
        versions = [resume]
        while (cut := shorter(versions[-1])) is not None:
            versions.append(cut)
        try:
            with TemporaryDirectory(prefix="jobhelper-", ignore_cleanup_errors=True) as folder:
                most = MOST_PAGES
                if layout is not None:
                    if layout.pages is None:
                        copy = Path(folder) / "own.docx"
                        shutil.copyfile(layout.file, copy)
                        layout.pages = self._word.count_pages(copy)
                    most = max(most, layout.pages)

                def fits(number: int) -> bool:
                    draft = Path(folder) / f"{number}.docx"
                    draft.write_bytes(write(versions[number])[0])
                    return self._word.count_pages(draft) <= most

                if fits(0):
                    return whole
                # Each version is shorter than the one before, so a few looks are enough.
                first = bisect_left(range(len(versions)), True, lo=1, key=fits)
        except WordError:
            return whole
        removed = min(first, len(versions) - 1)
        if not removed:
            return whole
        log_event("resume_shortened", job_id=job.id, points=removed)
        return write(versions[removed])

    # --- Folders and names ----------------------------------------------------------------

    def _batch_folder(self, batch: _Batch) -> Path:
        return self._folder(
            "batches",
            batch.id,
            batch.folder_path,
            lambda: _new_folder(self._folders.jobs, batch.name, ROOM_IN_BATCH),
        )

    def _job_folder(self, job: _Job) -> Path:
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

    def _is_missing(self, job: _Job, kind: FileKind) -> bool:
        with self._db.reading() as connection:
            row = newest_file(connection, kind, job_id=job.id)
        return row is None or not full_path(self.root, row["path"]).exists()

    def _write(
        self,
        owner: _Job | _Batch,
        folder: Path,
        kind: FileKind,
        stem: str,
        suffix: str,
        data: bytes,
    ) -> None:
        """Only for a file that is missing."""
        digest = _digest(data)
        job_id, batch = (owner.id, owner.batch) if isinstance(owner, _Job) else (None, owner)
        with self._db.writing() as connection:
            row = newest_file(connection, kind, job_id=job_id, batch_id=batch.id)
            if row is None:
                path = unique_path(folder, stem, suffix)
                connection.execute(
                    "INSERT INTO files (batch_id, job_id, kind, path, sha256, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        batch.id,
                        job_id,
                        kind,
                        self._saved_path(path),
                        digest,
                        utc_text(self._clock()),
                    ),
                )
            else:
                path = full_path(self.root, row["path"])
                connection.execute("UPDATE files SET sha256 = ? WHERE id = ?", (digest, row["id"]))
        write_atomic(path, data)

    # --- The folder view and files that are gone (Section 17.6) ----------------------------

    def tree(self) -> FileTree:
        with self._db.reading() as connection:
            files = connection.execute("SELECT * FROM files ORDER BY id").fetchall()
            jobs = connection.execute(
                "SELECT id, batch_id, title, company, folder_path FROM jobs ORDER BY position"
            ).fetchall()
            batches = connection.execute("SELECT id FROM batches ORDER BY id DESC").fetchall()
            known = [_read_batch(connection, row["id"]) for row in batches]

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
                data = self._data_for(row)
                path.parent.mkdir(parents=True, exist_ok=True)
                version = row["version"]
                if is_edited:
                    path, version = next_version_path(path)
                with self._db.writing() as connection:
                    if is_edited:
                        connection.execute(
                            "INSERT INTO files "
                            "(batch_id, job_id, kind, path, sha256, version, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (
                                row["batch_id"],
                                row["job_id"],
                                row["kind"],
                                self._saved_path(path),
                                _digest(data),
                                version,
                                utc_text(self._clock()),
                            ),
                        )
                    else:
                        connection.execute(
                            "UPDATE files SET sha256 = ? WHERE id = ?", (_digest(data), file_id)
                        )
                write_atomic(path, data)
            except OSError as error:
                log_event("file_not_created_again", kind=row["kind"], error=error)
                raise ApiError(
                    "not_saved",
                    "This file could not be saved. Check that the disk is not full.",
                    status=500,
                    retryable=True,
                ) from error
        self._events.publish("jobs")

    def _data_for(self, row: sqlite3.Row) -> bytes:
        if row["kind"] == "batch_summary":
            return self._summary(row["batch_id"])
        if row["kind"] == "notes":
            return self._notes(row["job_id"])
        with self._db.reading() as connection:
            job = _read_job(connection, row["job_id"])
        if row["kind"] == "posting":
            return _posting(job)
        contact = self._contacts.require()
        return self._resume(job, self._checked(job, contact), contact)

    # --- Opening --------------------------------------------------------------------------

    def open(self, job_id: int, what: Literal["resume", "notes", "folder"]) -> None:
        self.show(self._find(job_id, what))

    def open_pdf(self, job_id: int) -> None:
        """Makes a PDF beside the resume, unless there is one of the same resume already."""
        document = self._find(job_id, "resume")
        if not self._word.is_installed():
            raise ApiError("no_word", "This needs Microsoft Word on this laptop.", status=409)
        try:
            pdf = _pdf_of(document)
            if pdf is None:
                pdf = unique_path(document.parent, document.stem, ".pdf")
                with TemporaryDirectory(prefix="jobhelper-", ignore_cleanup_errors=True) as folder:
                    # A copy, because Dad may have the resume open.
                    copy, made = Path(folder) / "resume.docx", Path(folder) / "resume.pdf"
                    shutil.copyfile(document, copy)
                    self._word.save_pdf(copy, made)
                    write_atomic(pdf, made.read_bytes())
        except (WordError, OSError) as error:
            log_event("pdf_failed", job_id=job_id, error=error)
            raise ApiError(
                "pdf_failed",
                "The PDF could not be made. You can open the resume in Word and use Save As.",
                status=500,
                retryable=True,
            ) from error
        self.show(pdf)

    def _find(self, job_id: int, what: Literal["resume", "notes", "folder"]) -> Path:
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


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _last_name(saved: str | None) -> str | None:
    return PurePosixPath(saved).name if saved else None


def _new_folder(parent: Path, name: str, room: int) -> Path:
    left = PATH_LIMIT - path_length(parent)
    return unique_path(parent, name, reserve=min(room, left // 2))


def _read_batch(connection: sqlite3.Connection, batch_id: int) -> _Batch:
    row = connection.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    return _Batch(
        id=row["id"],
        name=batch_folder_name(date.fromisoformat(row["local_date"]), row["day_number"]),
        folder_path=row["folder_path"],
        asked_at=datetime.fromisoformat(row["created_at"]),
        instructions=row["instructions"],
        summary=StoredSummary.model_validate_json(row["summary_json"]),
    )


def _read_job(connection: sqlite3.Connection, job_id: int) -> _Job:
    row = connection.execute(
        "SELECT jobs.*, profiles.data_json, profiles.source_file FROM jobs "
        "JOIN batches ON batches.id = jobs.batch_id "
        "JOIN profiles ON profiles.id = batches.profile_id WHERE jobs.id = ?",
        (job_id,),
    ).fetchone()
    return _Job(
        id=row["id"],
        batch=_read_batch(connection, row["batch_id"]),
        position=row["position"],
        company=row["company"],
        title=row["title"],
        location=row["location"],
        posting_url=row["posting_url"],
        apply_url=row["apply_url"],
        description_text=row["description_text"],
        folder_path=row["folder_path"],
        verification=Verification.model_validate_json(row["verification_json"]),
        fit=Fit.model_validate_json(row["fit_json"]),
        notes=JobNotes.model_validate_json(row["notes_json"]),
        resume=TailoredResume.model_validate_json(row["resume_json"]),
        reasons=_REASONS.validate_json(row["changes_json"]),
        profile=Profile.model_validate_json(row["data_json"]),
        profile_file=row["source_file"],
    )


def _summary_facts(connection: sqlite3.Connection, batch: _Batch) -> SummaryFacts:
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


def _save_resume(connection: sqlite3.Connection, job_id: int, resume: TailoredResume) -> None:
    connection.execute(
        "UPDATE jobs SET resume_json = ? WHERE id = ?", (resume.model_dump_json(), job_id)
    )


def _add_warning(connection: sqlite3.Connection, batch_id: int, text: str) -> None:
    row = connection.execute(
        "SELECT summary_json FROM batches WHERE id = ?", (batch_id,)
    ).fetchone()
    summary = StoredSummary.model_validate_json(row["summary_json"])
    if text not in summary.warnings:
        summary.warnings.append(text)
        connection.execute(
            "UPDATE batches SET summary_json = ? WHERE id = ?",
            (summary.model_dump_json(), batch_id),
        )


def _posting(job: _Job) -> bytes:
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

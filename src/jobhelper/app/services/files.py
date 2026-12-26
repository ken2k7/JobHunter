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

from pydantic import TypeAdapter

from jobhelper.app.db.store import Database
from jobhelper.app.documents.changes import ResumeChange, resume_changes
from jobhelper.app.documents.notes import (
    NoteFacts,
    SummaryFacts,
    SummaryJob,
    make_batch_summary,
    make_notes,
)
from jobhelper.app.documents.resume import MOST_PAGES, make_resume, shorter
from jobhelper.app.documents.word import WordError, WordProgram
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.importing import StoredSummary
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

    @property
    def asked_on(self) -> date:
        """The worker counted from a later day. So a check here can't ask for fewer points."""
        return self.batch.asked_at.date()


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
        events: EventHub,
        folders: AppFolders,
        word: WordProgram,
        open_path: Callable[[Path], None],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._events = events
        self._folders = folders
        self._word = word
        self._open_path = open_path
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
            resume, data = self._fitting(job, resume, contact)
            stem = resume_file_stem(contact.full_name, job.company)
            self._write(job, folder, "resume", stem, ".docx", data)
        if self._is_missing(job, "notes"):
            data = self._notes(job, resume)
            self._write(job, folder, "notes", "Notes", ".docx", data)
        if self._is_missing(job, "posting"):
            self._write(job, folder, "posting", "Posting", ".txt", _posting(job))

    def _notes(self, job: _Job, resume: TailoredResume) -> bytes:
        facts = NoteFacts(
            company=job.company,
            title=job.title,
            location=job.location,
            posting_url=job.posting_url,
            apply_url=job.apply_url,
            verification=job.verification,
            fit=job.fit,
            notes=job.notes,
            changes=resume_changes(resume, job.profile, job.asked_on, job.reasons),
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

    def _make_summary(self, batch_id: int) -> None:
        with self._db.reading() as connection:
            batch = _read_batch(connection, batch_id)
            facts = _summary_facts(connection, batch)
        data = make_batch_summary(facts, self._clock())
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

    def _fitting(
        self, job: _Job, resume: TailoredResume, contact: ContactDetails
    ) -> tuple[TailoredResume, bytes]:
        """Two pages at most, if Word is there to count them. Older points go first."""

        def written(version: TailoredResume) -> bytes:
            return make_resume(version, job.profile, contact, self._clock())

        data = written(resume)
        if not self._word.is_installed():
            return resume, data
        versions = [resume]
        while (cut := shorter(versions[-1])) is not None:
            versions.append(cut)
        try:
            with TemporaryDirectory(prefix="jobhelper-", ignore_cleanup_errors=True) as folder:

                def fits(number: int) -> bool:
                    draft = Path(folder) / f"{number}.docx"
                    draft.write_bytes(written(versions[number]))
                    return self._word.count_pages(draft) <= MOST_PAGES

                if fits(0):
                    return resume, data
                # Each version is shorter than the one before, so a few looks are enough.
                first = bisect_left(range(len(versions)), True, lo=1, key=fits)
        except WordError:
            return resume, data
        removed = min(first, len(versions) - 1)
        if not removed:
            return resume, data
        chosen = versions[removed]
        log_event("resume_shortened", job_id=job.id, points=removed)
        with self._db.writing() as connection:
            _save_resume(connection, job.id, chosen)
        return chosen, written(chosen)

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
        digest = hashlib.sha256(data).hexdigest()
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

    # --- Opening --------------------------------------------------------------------------

    def open(self, job_id: int, what: Literal["resume", "notes", "folder"]) -> None:
        self._show(self._find(job_id, what))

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
        self._show(pdf)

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

    def _show(self, path: Path) -> None:
        try:
            self._open_path(path)
        except (OSError, subprocess.SubprocessError) as error:
            log_event("file_not_opened", error=error)
            raise ApiError(
                "not_opened",
                'This could not be opened. "Show folder" shows you where the file is.',
                status=500,
            ) from error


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
        summary=StoredSummary.model_validate_json(row["summary_json"]),
    )


def _read_job(connection: sqlite3.Connection, job_id: int) -> _Job:
    row = connection.execute(
        "SELECT jobs.*, profiles.data_json FROM jobs "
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
    )


def _summary_facts(connection: sqlite3.Connection, batch: _Batch) -> SummaryFacts:
    rows = connection.execute(
        "SELECT * FROM jobs WHERE batch_id = ? ORDER BY position", (batch.id,)
    ).fetchall()
    return SummaryFacts(
        title=batch.name,
        asked_at=batch.asked_at,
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

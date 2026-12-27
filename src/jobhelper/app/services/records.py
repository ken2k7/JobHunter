"""What is saved about a search and a job, in one piece for making files and for the chat."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from pydantic import TypeAdapter

from jobhelper.app.errors import ApiError
from jobhelper.app.services.importing import StoredSummary
from jobhelper.app.services.versions import ResumeState, Version, newest_version
from jobhelper.shared.models import (
    ChangeReason,
    CoverLetter,
    Fit,
    JobNotes,
    Profile,
    TailoredResume,
    Verification,
)
from jobhelper.shared.paths import batch_folder_name

_REASONS = TypeAdapter(list[ChangeReason])


@dataclass(frozen=True)
class BatchRecord:
    id: int
    name: str
    folder_path: str | None
    asked_at: datetime
    instructions: str
    summary: StoredSummary


@dataclass(frozen=True)
class JobRecord:
    id: int
    batch: BatchRecord
    position: int
    company: str
    title: str
    location: str | None
    posting_url: str
    apply_url: str | None
    description_text: str
    folder_path: str | None
    files_state: str
    verification: Verification
    fit: Fit
    notes: JobNotes
    profile: Profile  # The one that was approved when the search started.
    profile_file: str | None  # Dad's file that this profile was read from.
    resume_version: Version | None  # Empty until the file is made.
    letter_version: Version | None
    state: ResumeState
    letter: CoverLetter | None
    work_authorization: str  # As it was when the search started.


def read_batch(connection: sqlite3.Connection, batch_id: int) -> BatchRecord:
    row = connection.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    return BatchRecord(
        id=row["id"],
        name=batch_folder_name(date.fromisoformat(row["local_date"]), row["day_number"]),
        folder_path=row["folder_path"],
        asked_at=datetime.fromisoformat(row["created_at"]),
        instructions=row["instructions"],
        summary=StoredSummary.model_validate_json(row["summary_json"]),
    )


def read_job(connection: sqlite3.Connection, job_id: int) -> JobRecord:
    row = connection.execute(
        "SELECT jobs.*, profiles.data_json, profiles.source_file, "
        "batches.preferences_json FROM jobs "
        "JOIN batches ON batches.id = jobs.batch_id "
        "JOIN profiles ON profiles.id = batches.profile_id WHERE jobs.id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ApiError("not_found", "This job doesn't exist any more.", status=404)
    resume = newest_version(connection, job_id, "resume")
    letter = newest_version(connection, job_id, "cover_letter")
    state = (
        resume.resume()
        if resume
        else ResumeState(
            TailoredResume.model_validate_json(row["resume_json"]),
            _REASONS.validate_json(row["changes_json"]),
        )
    )
    saved_letter = row["letter_json"]
    return JobRecord(
        id=row["id"],
        batch=read_batch(connection, row["batch_id"]),
        position=row["position"],
        company=row["company"],
        title=row["title"],
        location=row["location"],
        posting_url=row["posting_url"],
        apply_url=row["apply_url"],
        description_text=row["description_text"],
        folder_path=row["folder_path"],
        files_state=row["files_state"],
        verification=Verification.model_validate_json(row["verification_json"]),
        fit=Fit.model_validate_json(row["fit_json"]),
        notes=JobNotes.model_validate_json(row["notes_json"]),
        profile=Profile.model_validate_json(row["data_json"]),
        profile_file=row["source_file"],
        resume_version=resume,
        letter_version=letter,
        state=state,
        letter=CoverLetter.model_validate_json(saved_letter) if saved_letter else None,
        work_authorization=json.loads(row["preferences_json"]).get("work_authorization", ""),
    )


def add_warning(connection: sqlite3.Connection, batch_id: int, text: str) -> None:
    """A message on the page of the search."""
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

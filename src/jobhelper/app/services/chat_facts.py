"""Collects what a chat knows: records, and the exact words of the files (SPEC.md Section 18.2)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from jobhelper.app.chat.context import (
    JobFacts,
    OneResume,
    SharedFacts,
    change_text,
    job_request,
    shared_request,
)
from jobhelper.app.services.chat_log import ChatChange, details_of
from jobhelper.app.services.documents import Documents
from jobhelper.app.services.files import Files
from jobhelper.app.services.records import JobRecord, read_job
from jobhelper.app.services.statuses import read_statuses
from jobhelper.shared.engines.base import ChatImage, ChatRequest, ChatTurn
from jobhelper.shared.letters import letter_text
from jobhelper.shared.models import ContactDetails, Preferences, Profile
from jobhelper.shared.truth import lines_of

_FILES = {"resume": "resume", "cover_letter": "cover letter"}


class ChatFacts:
    def __init__(self, files: Files, documents: Documents) -> None:
        self._files = files
        self._documents = documents

    def for_job(
        self,
        connection: sqlite3.Connection,
        job_id: int,
        question: str,
        image: ChatImage | None,
        history: Sequence[ChatTurn],
        contact: ContactDetails | None,
    ) -> ChatRequest:
        job = read_job(connection, job_id)
        row = connection.execute("SELECT status_id, note FROM jobs WHERE id = ?", (job_id,))
        status_id, note = row.fetchone()
        labels = {status.id: status.label for status in read_statuses(connection)}
        letter = letter_text(job.letter) if job.letter else ""
        facts = JobFacts(
            title=job.title,
            company=job.company,
            location=job.location or "",
            status=labels[status_id],
            fit=job.fit,
            posting=job.description_text,
            about=f"{job.notes.company}\n{job.notes.position}",
            asked_for=job.batch.instructions,
            resume=self._resume(job),
            letter=self._files.words(job, "cover_letter") or letter,
            changes=job.resume_version.changes if job.resume_version else [],
            own_resume=self._documents.original_words(job),
            profile=_newest_profile(connection) or job.profile,
            work_authorization=_right_to_work(connection) or job.work_authorization,
            note=note,
        )
        return job_request(facts, question, image, history, contact)

    def for_several(
        self,
        connection: sqlite3.Connection,
        jobs: Sequence[int],
        question: str,
        history: Sequence[ChatTurn],
        contact: ContactDetails | None,
    ) -> ChatRequest:
        found = [read_job(connection, job_id) for job_id in jobs]
        facts = SharedFacts(
            jobs=[
                OneResume(
                    title=job.title,
                    company=job.company,
                    location=job.location or "",
                    gaps=job.fit.gaps,
                    resume=self._resume(job),
                )
                for job in found
            ],
            own_resume=self._documents.original_words(found[0]),
            profile=_newest_profile(connection) or found[0].profile,
        )
        return shared_request(facts, question, history, contact)

    def _resume(self, job: JobRecord) -> str:
        """The file as it is now. Its lines are enough while the file is still being made."""
        saved = (line.text for line in lines_of(job.state.resume))
        return self._files.words(job, "resume") or "\n".join(saved)


def _newest_profile(connection: sqlite3.Connection) -> Profile | None:
    row = connection.execute("SELECT data_json FROM profiles WHERE state = 'approved'").fetchone()
    return Profile.model_validate_json(row["data_json"]) if row else None


def _right_to_work(connection: sqlite3.Connection) -> str:
    row = connection.execute("SELECT data_json FROM preferences").fetchone()
    return Preferences.model_validate_json(row["data_json"]).work_authorization if row else ""


# --- What was said before -----------------------------------------------------------------


def _what_happened(change: ChatChange) -> str:
    """So that the AI remembers what it did, also after "Undo"."""
    name = f"{_FILES[change.kind]} for {change.title} at {change.company}"
    if change.undone:
        return f"(The {name} was changed, and then he took this change back.)"
    lines = [f"- Not done: {text}" for text in change.not_done]
    if change.state == "done":
        lines = [f"(The {name} was changed:", *map(change_text, change.changes), *lines, ")"]
    elif change.state == "nothing":
        lines = [f"(The {name} was not changed.", *lines, ")"]
    else:
        lines = [f"(The {name} could not be changed because of a problem.)"]
    return "\n".join(lines)


def remembered_words(rows: Sequence[sqlite3.Row]) -> list[ChatTurn]:
    """Every message, with the resumes that it was about and what it changed."""
    turns = []
    for row in rows:
        details = details_of(row)
        about = ", ".join(f"{job.title} at {job.company}" for job in details.jobs)
        parts = [
            f"(For these resumes: {about})" if about else "",
            row["content"],
            *map(_what_happened, details.changes),
        ]
        if text := "\n".join(filter(None, parts)):
            turns.append(ChatTurn(role=row["role"], text=text))
    return turns

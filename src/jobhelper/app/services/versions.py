"""Every version of a resume and a cover letter (SPEC.md Sections 14.2 and 16.3).

A new version never replaces an old one, so each change can be taken back.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Literal

from pydantic import TypeAdapter

from jobhelper.app.documents.changes import ResumeChange
from jobhelper.shared.models import ChangeReason, CoverLetter, TailoredResume
from jobhelper.shared.truth import Addition

DocumentKind = Literal["resume", "cover_letter"]
# "older": a job that was saved before there were versions. "asked": Dad pressed a button.
MadeBy = Literal["search", "older", "asked", "chat", "together", "undo"]

_REASONS = TypeAdapter(list[ChangeReason])
_ADDITIONS = TypeAdapter(list[Addition])
_NAMES = TypeAdapter(list[str])
_CHANGES = TypeAdapter(list[ResumeChange])


@dataclass(frozen=True)
class ResumeState:
    """A resume with everything that is needed to make its file or to change it again."""

    resume: TailoredResume
    reasons: list[ChangeReason] = field(default_factory=list)
    additions: list[Addition] = field(default_factory=list)  # Facts that Dad gave in a chat.
    left_out: list[str] = field(default_factory=list)  # Facts that he does not want in it.


@dataclass(frozen=True)
class Version:
    number: int
    made_by: MadeBy
    changes: list[ResumeChange]  # Compared with Dad's own resume, or with the letter before.
    created_at: str
    _row: sqlite3.Row

    @property
    def shows(self) -> int:
        """The version whose words these are. After "Undo", that is an earlier one."""
        return int(self._row["same_as"] or self.number)

    def resume(self) -> ResumeState:
        return ResumeState(
            resume=TailoredResume.model_validate_json(self._row["content_json"]),
            reasons=_REASONS.validate_json(self._row["reasons_json"]),
            additions=_ADDITIONS.validate_json(self._row["additions_json"]),
            left_out=_NAMES.validate_json(self._row["left_out_json"]),
        )

    def letter(self) -> CoverLetter:
        return CoverLetter.model_validate_json(self._row["content_json"])


def _version(row: sqlite3.Row | None) -> Version | None:
    if row is None:
        return None
    return Version(
        number=row["version"],
        made_by=row["made_by"],
        changes=_CHANGES.validate_json(row["changes_json"]),
        created_at=row["created_at"],
        _row=row,
    )


def newest_version(
    connection: sqlite3.Connection, job_id: int, kind: DocumentKind
) -> Version | None:
    return _version(
        connection.execute(
            "SELECT * FROM document_versions WHERE job_id = ? AND kind = ? "
            "ORDER BY version DESC LIMIT 1",
            (job_id, kind),
        ).fetchone()
    )


def one_version(
    connection: sqlite3.Connection, job_id: int, kind: DocumentKind, number: int
) -> Version | None:
    return _version(
        connection.execute(
            "SELECT * FROM document_versions WHERE job_id = ? AND kind = ? AND version = ?",
            (job_id, kind, number),
        ).fetchone()
    )


def _save(
    connection: sqlite3.Connection,
    job_id: int,
    kind: DocumentKind,
    changes: list[ResumeChange],
    made_by: MadeBy,
    now: str,
    same_as: int | None,
    **content: str,
) -> int:
    newest = newest_version(connection, job_id, kind)
    number = newest.number + 1 if newest else 1
    values = {
        "reasons": "[]",
        "additions": "[]",
        "left_out": "[]",
        **content,
        "job_id": job_id,
        "kind": kind,
        "version": number,
        "changes": _CHANGES.dump_json(changes).decode(),
        "made_by": made_by,
        "same_as": same_as,
        "now": now,
    }
    connection.execute(
        "INSERT INTO document_versions (job_id, kind, version, content_json, reasons_json, "
        "additions_json, left_out_json, changes_json, made_by, same_as, created_at) VALUES "
        "(:job_id, :kind, :version, :content, :reasons, :additions, :left_out, :changes, "
        ":made_by, :same_as, :now)",
        values,
    )
    return number


def save_resume(
    connection: sqlite3.Connection,
    job_id: int,
    state: ResumeState,
    changes: list[ResumeChange],
    made_by: MadeBy,
    now: str,
    same_as: int | None = None,
) -> int:
    content, reasons = state.resume.model_dump_json(), _REASONS.dump_json(state.reasons).decode()
    if made_by != "older":  # An update leaves every record as it was.
        connection.execute(
            "UPDATE jobs SET resume_json = ?, changes_json = ? WHERE id = ?",
            (content, reasons, job_id),
        )
    return _save(
        connection,
        job_id,
        "resume",
        changes,
        made_by,
        now,
        same_as,
        content=content,
        reasons=reasons,
        additions=_ADDITIONS.dump_json(state.additions).decode(),
        left_out=_NAMES.dump_json(state.left_out).decode(),
    )


def save_letter(
    connection: sqlite3.Connection,
    job_id: int,
    letter: CoverLetter,
    changes: list[ResumeChange],
    made_by: MadeBy,
    now: str,
    same_as: int | None = None,
) -> int:
    content = letter.model_dump_json()
    connection.execute("UPDATE jobs SET letter_json = ? WHERE id = ?", (content, job_id))
    return _save(
        connection, job_id, "cover_letter", changes, made_by, now, same_as, content=content
    )

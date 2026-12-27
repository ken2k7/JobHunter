"""Saved jobs: the list, one job, and Dad's changes (SPEC.md Sections 16, 17.4 and 17.5)."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, StringConstraints

from jobhelper.app.db.store import Database
from jobhelper.app.documents.changes import ResumeChange
from jobhelper.app.errors import ApiError
from jobhelper.app.services.files import FileKind, full_path, newest_file
from jobhelper.app.services.statuses import read_statuses
from jobhelper.app.services.versions import newest_version
from jobhelper.shared.letters import letter_text
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    CoverLetter,
    Fit,
    FitLabel,
    JobNotes,
    Verification,
    utc_now,
    utc_text,
)

PAGE = 50
PAGES_FROM = 200  # A shorter list is sent as one piece.
SAME_NOTE = timedelta(minutes=10)  # Typing with short breaks is one change of the note.
FIRST = ("to_apply", "applying")  # Jobs that still need something from Dad.
MATCHES: tuple[FitLabel, ...] = ("strong", "good", "stretch")

Order = Literal["best", "company", "-company", "match", "-match", "status", "-status"]
Origin = Literal["app", "excel", "system"]
EventKind = Literal["created", "status", "note", "opened_posting", "opened_resume", "follow_up"]
Note = Annotated[str, StringConstraints(max_length=10_000)]


class JobRow(BaseModel):
    id: int
    batch_id: int
    company: str
    title: str
    location: str | None
    fit_label: FitLabel
    is_verified: bool  # The page was open when the search looked at it.
    status_id: str
    applied_on: date | None
    follow_up_on: date | None
    updated_at: str  # Send this back with a change. It proves that Dad saw the newest version.


class JobList(BaseModel):
    jobs: list[JobRow]
    matching: int  # Jobs that fit the filters, also on later pages.
    next_offset: int | None
    counts: dict[str, int]  # All saved jobs for each status, whatever the filters are.


class JobFilter(BaseModel):
    search: Annotated[str, StringConstraints(max_length=200)] = ""
    status: str = ""
    match: FitLabel | Literal[""] = ""
    batch: int | None = None
    sort: Order = "best"
    offset: int = 0


class JobEvent(BaseModel):
    kind: EventKind
    old_value: str | None
    new_value: str | None
    origin: Origin
    created_at: str


class JobDetails(JobRow):
    note: str
    posting_url: str
    source: str
    posted_on: date | None
    closes_on: date | None
    salary_text: str | None
    posting_text: str
    verification: Verification
    fit: Fit
    notes: JobNotes
    resume_changes: list[ResumeChange]  # Everything that is not as in Dad's own resume.
    are_changes_known: bool  # Not for a moment after an update, for jobs from before.
    has_left_out_lines: bool  # They can be put back.
    cover_letter: str | None  # The text between the address and the name. Empty without a letter.
    files_state: Literal["pending", "ready", "failed"]
    resume_path: str | None  # Where the file is now. Empty if it is not there.
    cover_letter_path: str | None
    found_at: str
    events: list[JobEvent]  # The newest first.


class JobChange(BaseModel):
    """Fields that are left out stay as they are."""

    model_config = {"extra": "forbid"}

    updated_at: str
    status_id: str = ""
    note: Note = ""
    applied_on: date | None = None
    follow_up_on: date | None = None


class SavedJob(BaseModel):
    job: JobDetails
    counts: dict[str, int]


def plain(text: str) -> str:
    """Capitals and accents make no difference when Dad searches."""
    split = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in split if not unicodedata.combining(c))


class Jobs:
    def __init__(
        self, db: Database, files_root: Path, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._db = db
        self._files_root = files_root
        self._clock = clock

    # --- Reading --------------------------------------------------------------------------

    def search(self, wanted: JobFilter) -> JobList:
        with self._db.reading() as connection:
            rows = connection.execute(
                "SELECT id, batch_id, company, title, location, fit_label, fit_score, status_id, "
                "applied_on, follow_up_on, created_at, updated_at, verification_json FROM jobs"
            ).fetchall()
            order = {status.id: n for n, status in enumerate(read_statuses(connection))}
        found = _sorted([row for row in rows if _matches(row, wanted)], wanted.sort, order)
        end = wanted.offset + (PAGE if len(found) >= PAGES_FROM else len(found))
        return JobList(
            jobs=[JobRow.model_validate(_row(row)) for row in found[wanted.offset : end]],
            matching=len(found),
            next_offset=end if end < len(found) else None,
            counts=Counter(row["status_id"] for row in rows),
        )

    def get(self, job_id: int) -> JobDetails:
        with self._db.reading() as connection:
            return self._details(connection, _find(connection, job_id))

    def saved(self, job_id: int) -> SavedJob:
        """The job as it is, in the shape that also answers a change."""
        with self._db.reading() as connection:
            return self._saved(connection, job_id)

    def _details(self, connection: sqlite3.Connection, row: sqlite3.Row) -> JobDetails:
        events = connection.execute(
            "SELECT * FROM job_events WHERE job_id = ? ORDER BY id DESC", (row["id"],)
        )
        version = newest_version(connection, row["id"], "resume")
        changes = version.changes if version else []
        letter = row["letter_json"]
        return JobDetails.model_validate(
            _row(row)
            | {
                "posting_text": row["description_text"],
                "verification": json.loads(row["verification_json"]),
                "fit": json.loads(row["fit_json"]),
                "notes": json.loads(row["notes_json"]),
                "resume_changes": changes,
                "are_changes_known": version is not None or row["files_state"] != "ready",
                "has_left_out_lines": any(change.kind == "left_out" for change in changes),
                "cover_letter": letter_text(CoverLetter.model_validate_json(letter))
                if letter
                else None,
                "resume_path": self._path(connection, "resume", row["id"]),
                "cover_letter_path": self._path(connection, "cover_letter", row["id"]),
                "found_at": row["created_at"],
                "events": [dict(event) for event in events],
            }
        )

    def _path(self, connection: sqlite3.Connection, kind: FileKind, job_id: int) -> str | None:
        file = newest_file(connection, kind, job_id=job_id)
        path = full_path(self._files_root, file["path"]) if file else None
        return str(path) if path and path.exists() else None

    # --- Changing -------------------------------------------------------------------------

    def change(self, job_id: int, change: JobChange) -> SavedJob:
        """Refuses a change to an old version, so nothing from Excel is lost without a word."""
        with self._db.writing() as connection:
            job = _find(connection, job_id)
            if job["updated_at"] != change.updated_at:
                raise ApiError(
                    "changed",
                    "This job was changed somewhere else. You now see the newest version.",
                    status=409,
                    latest=self._details(connection, job),
                )
            given = change.model_dump(mode="json", exclude_unset=True, exclude={"updated_at"})
            self._save(connection, job, given, "app")
            return self._saved(connection, job_id)

    def opened(self, job_id: int, kind: Literal["opened_posting", "opened_resume"]) -> SavedJob:
        """Opening the posting of a new job means that Dad starts to apply."""
        with self._db.writing() as connection:
            job = _find(connection, job_id)
            self._event(connection, job_id, kind, None, None, "app")
            if kind == "opened_posting" and job["status_id"] == "to_apply":
                self._save(connection, job, {"status_id": "applying"}, "app")
            return self._saved(connection, job_id)

    # --- Changes from Excel, which come inside a transaction of the tracker ---------------

    def change_from_excel(
        self, connection: sqlite3.Connection, job_id: int, given: dict[str, Any]
    ) -> None:
        self._save(connection, _find(connection, job_id), given, "excel")

    def refuse_from_excel(self, connection: sqlite3.Connection, job_id: int, status: str) -> None:
        """The app keeps its own status. The history shows what was in Excel."""
        now = _find(connection, job_id)["status_id"]
        self._event(connection, job_id, "status", now, status, "excel")
        self._event(connection, job_id, "status", status, now, "system")

    def _saved(self, connection: sqlite3.Connection, job_id: int) -> SavedJob:
        counts = connection.execute("SELECT status_id, COUNT(*) FROM jobs GROUP BY status_id")
        return SavedJob(
            job=self._details(connection, _find(connection, job_id)),
            counts=dict(counts.fetchall()),
        )

    def _save(
        self, connection: sqlite3.Connection, job: sqlite3.Row, given: dict[str, Any], by: Origin
    ) -> None:
        new = {name: value for name, value in given.items() if value != job[name]}
        if not new:
            return
        if "status_id" in new:
            status = next((s for s in read_statuses(connection) if s.id == new["status_id"]), None)
            if status is None or status.is_archived:
                raise ApiError("not_found", "This status doesn't exist any more.", status=404)
            if new["status_id"] == "applied" and not given.get("applied_on", job["applied_on"]):
                new["applied_on"] = self._clock().astimezone().date().isoformat()
        for name, kind in _EVENTS.items():
            if name in new:
                self._event(connection, job["id"], kind, job[name], new[name], by)
        columns = ", ".join(f"{name} = :{name}" for name in new)
        connection.execute(
            f"UPDATE jobs SET {columns}, updated_at = :now WHERE id = :id",  # noqa: S608
            {**new, "now": _next_version(job["updated_at"], self._clock()), "id": job["id"]},
        )
        log_event("job_changed", job_id=job["id"], fields=" ".join(sorted(new)))

    def _event(
        self,
        connection: sqlite3.Connection,
        job_id: int,
        kind: EventKind,
        old: str | None,
        new: str | None,
        by: Origin,
    ) -> None:
        now = self._clock()
        if kind == "note":
            last = connection.execute(
                "SELECT * FROM job_events WHERE job_id = ? ORDER BY id DESC LIMIT 1", (job_id,)
            ).fetchone()
            if (
                last is not None
                and (last["kind"], last["origin"]) == ("note", by)
                and last["created_at"] >= utc_text(now - SAME_NOTE)
            ):
                connection.execute(
                    "UPDATE job_events SET new_value = ? WHERE id = ?", (new, last["id"])
                )
                return
        connection.execute(
            "INSERT INTO job_events (job_id, kind, old_value, new_value, origin, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, kind, old, new, by, utc_text(now)),
        )


# Column names, and what the history calls a change of them.
_EVENTS: dict[str, EventKind] = {
    "status_id": "status",
    "note": "note",
    "follow_up_on": "follow_up",
}


def _next_version(old: str, now: datetime) -> str:
    """Later than the last version, also when two changes happen in the same moment."""
    later = max(now, datetime.fromisoformat(old) + timedelta(microseconds=1))
    return later.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _find(connection: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    if row is None:
        raise ApiError("not_found", "This job doesn't exist any more.", status=404)
    return row


def _row(row: sqlite3.Row) -> dict[str, Any]:
    verification = Verification.model_validate_json(row["verification_json"])
    return dict(row) | {"is_verified": verification.state == "confirmed_open"}


def _matches(row: sqlite3.Row, wanted: JobFilter) -> bool:
    if wanted.status and row["status_id"] != wanted.status:
        return False
    if wanted.match and row["fit_label"] != wanted.match:
        return False
    if wanted.batch is not None and row["batch_id"] != wanted.batch:
        return False
    text = plain(f"{row['company']} {row['title']} {row['location'] or ''}")
    return all(word in text for word in plain(wanted.search).split())


def _sorted(rows: list[sqlite3.Row], sort: Order, statuses: dict[str, int]) -> list[sqlite3.Row]:
    """Each step keeps the order of the step before for rows that are equal."""

    def match(row: sqlite3.Row) -> int:
        return MATCHES.index(row["fit_label"])

    rows = sorted(rows, key=lambda row: (row["created_at"], row["fit_score"]), reverse=True)
    rows.sort(key=match)
    rows.sort(key=lambda row: row["status_id"] not in FIRST)
    keys: dict[str, Callable[[sqlite3.Row], Any]] = {
        "company": lambda row: plain(row["company"]),
        "match": match,
        "status": lambda row: statuses[row["status_id"]],
    }
    if sort != "best":
        rows.sort(key=keys[sort.removeprefix("-")], reverse=sort.startswith("-"))
    return rows

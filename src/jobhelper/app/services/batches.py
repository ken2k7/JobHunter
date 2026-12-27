"""Searches: starting one, following it and saying how it went (SPEC.md Section 4.4)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.employers import Employers
from jobhelper.app.services.files import Files
from jobhelper.app.services.importing import StoredSummary, import_batch
from jobhelper.app.services.preferences import PreferenceStore
from jobhelper.app.services.profile import Profiles
from jobhelper.app.services.requests import RequestInfo, Requests, request_info
from jobhelper.app.services.settings import read_value
from jobhelper.shared.exchange import ResultPackage
from jobhelper.shared.models import (
    BatchCounts,
    BatchPayload,
    Fit,
    FitLabel,
    KnownJob,
    Preferences,
    SourceFailure,
    Verification,
    utc_now,
    utc_text,
)
from jobhelper.shared.privacy import find_contact_details

Outcome = Literal["running", "ready", "few", "none", "partial", "failed", "cancelled"]
# Reasons that are about the job itself, and not for example a repeat of another one.
WEAK = ("weak_match", "missing_requirement", "unverified", "against_instructions")


class BatchInfo(BaseModel):
    id: int
    local_date: str
    day_number: int
    created_at: str
    instructions: str  # Dad's own words for this search. Mostly empty.
    outcome: Outcome
    job_count: int  # Jobs that this search added.
    websites_failed: bool
    request: RequestInfo


class BatchesInfo(BaseModel):
    batches: list[BatchInfo]  # The newest first.
    seen_batch: int  # Dad closed the message about this one.


class BatchJob(BaseModel):
    """A brief note on one job."""

    id: int
    title: str
    company: str
    fit_label: FitLabel
    reason: str
    is_verified: bool


class BatchDetails(BaseModel):
    batch: BatchInfo
    jobs: list[BatchJob]
    wanted: int
    summary: str
    counts: BatchCounts
    searches: list[str]
    failed_sources: list[SourceFailure]
    warnings: list[str]


def _outcome(request: RequestInfo, summary: StoredSummary, jobs: int, wanted: int) -> Outcome:
    if request.state in ("failed", "cancelled"):
        return "cancelled" if request.state == "cancelled" else "failed"
    if request.active:
        return "running"
    if jobs == 0:
        return "none"
    if summary.partial:
        return "partial"
    left_out = any(summary.counts.removed.get(reason) for reason in WEAK)
    return "few" if jobs < wanted and left_out else "ready"


def announcement(batch: BatchInfo) -> str | None:
    """The Windows notification. The same words are in ``copy.ts`` (Section 17.8)."""
    ready = "1 new job is ready." if batch.job_count == 1 else f"{batch.job_count} jobs are ready."
    matches = "1 good match" if batch.job_count == 1 else f"{batch.job_count} good matches"
    missing = "websites could not be checked" if batch.websites_failed else "work did not finish"
    texts: dict[Outcome, str] = {
        "ready": ready.replace("jobs are", "new jobs are"),
        "few": f"I found {matches}. I left out weaker matches instead of filling the list.",
        "none": "No good matches this time. Try adding another role or location.",
        "partial": f"{ready} Some {missing}.",
        "failed": "This search didn't finish. Your saved jobs are safe.",
    }
    return texts.get(batch.outcome)


class Batches:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        profiles: Profiles,
        preferences: PreferenceStore,
        employers: Employers,
        requests: Requests,
        files: Files,
        events: EventHub,
        notify: Callable[[str], None],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._profiles = profiles
        self._preferences = preferences
        self._employers = employers
        self._requests = requests
        self._files = files
        self._events = events
        self._notify = notify
        self._clock = clock
        requests.importers["batch"] = self._import
        requests.when_finished["batch"] = self._finished
        requests.restarts["batch"] = self._start_again

    # --- Reading --------------------------------------------------------------------------

    def info(self) -> BatchesInfo:
        with self._db.reading() as connection:
            rows = connection.execute("SELECT * FROM batches ORDER BY id DESC").fetchall()
            return BatchesInfo(
                batches=_infos(connection, rows),
                seen_batch=read_value(connection, "seen_batch") or 0,
            )

    def details(self, batch_id: int) -> BatchDetails:
        with self._db.reading() as connection:
            rows = connection.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchall()
            if not rows:
                raise ApiError("not_found", "This search doesn't exist.", status=404)
            [batch] = _infos(connection, rows)
            jobs = connection.execute(
                "SELECT id, title, company, fit_label, fit_json, verification_json FROM jobs "
                "WHERE batch_id = ? ORDER BY position",
                (batch_id,),
            ).fetchall()
        summary = StoredSummary.model_validate_json(rows[0]["summary_json"])
        return BatchDetails(
            batch=batch,
            jobs=[
                BatchJob(
                    **{name: job[name] for name in ("id", "title", "company", "fit_label")},
                    reason=next(iter(Fit.model_validate_json(job["fit_json"]).reasons), ""),
                    is_verified=Verification.model_validate_json(job["verification_json"]).state
                    == "confirmed_open",
                )
                for job in jobs
            ],
            wanted=_wanted(rows[0]),
            summary=summary.summary,
            counts=summary.counts,
            searches=summary.searches,
            failed_sources=summary.failed_sources,
            warnings=summary.warnings,
        )

    # --- Starting -------------------------------------------------------------------------

    def _start_again(self, request_id: str) -> RequestInfo:
        with self._db.reading() as connection:
            row = connection.execute(
                "SELECT instructions FROM batches WHERE request_id = ?", (request_id,)
            ).fetchone()
        return self.start(row["instructions"])

    def start(self, instructions: str = "") -> RequestInfo:
        """``instructions`` are for this search only and change no saved preference."""
        profile = self._profiles.info().approved
        if profile is None:
            raise ApiError("no_approved_profile", "Please approve your profile first.", status=409)
        preferences = self._preferences.require()
        now = self._clock()

        def save_batch(connection: sqlite3.Connection, request_id: str) -> None:
            today = now.astimezone().date().isoformat()
            connection.execute(
                "INSERT INTO batches (request_id, local_date, day_number, profile_id, "
                "preferences_json, instructions, created_at) "
                "SELECT ?, ?, (SELECT COALESCE(MAX(day_number), 0) + 1 FROM batches "
                "WHERE local_date = ?), id, ?, ?, ? FROM profiles WHERE version = ?",
                (
                    request_id,
                    today,
                    today,
                    preferences.model_dump_json(),
                    instructions,
                    utc_text(now),
                    profile.version,
                ),
            )

        payload = BatchPayload(
            profile=profile.data,
            preferences=preferences,
            employers=[employer for employer in self._employers.all() if employer.enabled],
            known_jobs=self._known_jobs(),
            instructions=instructions,
        )
        return self._requests.start("batch", payload, save_batch)

    def _known_jobs(self) -> list[KnownJob]:
        """Jobs that should not come back.

        An address that looks like a contact detail is left out, because the privacy guard would
        stop the whole search. If that job is found again, the import recognizes it.
        """
        contact = self._contacts.read()
        with self._db.reading() as connection:
            rows = connection.execute("SELECT fingerprint, canonical_url FROM jobs").fetchall()
        return [
            KnownJob(fingerprint=row["fingerprint"], canonical_url=row["canonical_url"])
            for row in rows
            if not find_contact_details(row["canonical_url"], contact)
        ]

    # --- The result -----------------------------------------------------------------------

    def _import(
        self, connection: sqlite3.Connection, request_id: str, package: ResultPackage
    ) -> None:
        import_batch(connection, request_id, package, utc_text(self._clock()))

    def _finished(self, request_id: str) -> None:
        self._events.publish("jobs")
        self._events.publish("employers")
        # Dad can read about the jobs now. The message comes when their files are there too.
        self._files.make_waiting()
        with self._db.reading() as connection:
            rows = connection.execute(
                "SELECT * FROM batches WHERE request_id = ?", (request_id,)
            ).fetchall()
            batches = _infos(connection, rows)
        for batch in batches:
            if text := announcement(batch):
                self._notify(text)


def _wanted(row: sqlite3.Row) -> int:
    return Preferences.model_validate_json(row["preferences_json"]).batch_size


def _infos(connection: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[BatchInfo]:
    requests = {
        row["id"]: request_info(row)
        for row in connection.execute("SELECT * FROM requests WHERE type = 'batch'")
    }
    counts: dict[int, int] = dict(
        connection.execute("SELECT batch_id, COUNT(*) FROM jobs GROUP BY batch_id").fetchall()
    )
    found = []
    for row in rows:
        request = requests[row["request_id"]]
        summary = StoredSummary.model_validate_json(row["summary_json"])
        jobs = counts.get(row["id"], 0)
        found.append(
            BatchInfo(
                id=row["id"],
                local_date=row["local_date"],
                day_number=row["day_number"],
                created_at=row["created_at"],
                instructions=row["instructions"],
                outcome=_outcome(request, summary, jobs, _wanted(row)),
                job_count=jobs,
                websites_failed=bool(summary.failed_sources),
                request=request,
            )
        )
    return found

"""Saves the jobs of a finished search (SPEC.md Sections 4.4 and 9.10).

Everything here runs inside the transaction that also marks the request as imported. If the app
closes in the middle, nothing is saved and the same result is read again at the next start.
"""

from __future__ import annotations

import json
import sqlite3

from pydantic import BaseModel

from jobhelper.shared.exchange import ResultPackage
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    BatchCounts,
    BatchResult,
    EmployerCheck,
    FinalJob,
    SourceFailure,
)


class StoredSummary(BaseModel):
    """``batches.summary_json``. It is empty until the result arrives."""

    partial: bool = False
    summary: str = ""
    counts: BatchCounts = BatchCounts()
    searches: list[str] = []
    failed_sources: list[SourceFailure] = []
    employer_checks: list[EmployerCheck] = []
    warnings: list[str] = []


def import_batch(
    connection: sqlite3.Connection, request_id: str, package: ResultPackage, now: str
) -> None:
    result = BatchResult.model_validate_json(package.files["batch.json"])
    jobs = [FinalJob.model_validate_json(package.files[name]) for name in result.job_files]
    batch = connection.execute(
        "SELECT id, created_at FROM batches WHERE request_id = ?", (request_id,)
    ).fetchone()
    added = 0
    for job in jobs:
        if _is_saved(connection, batch["id"], job):
            continue
        added += 1
        _insert_job(connection, batch["id"], added, job, package.text(job.posting_file), now)
    summary = StoredSummary(
        partial=package.manifest.state == "partial", **result.model_dump(exclude={"job_files"})
    )
    connection.execute(
        "UPDATE batches SET summary_json = ?, imported_at = ? WHERE id = ?",
        (summary.model_dump_json(), now, batch["id"]),
    )
    for check in result.employer_checks:
        _save_check(connection, check, batch["created_at"], now)
    log_event("batch_imported", request_id=request_id, added=added, received=len(jobs))


def _is_saved(connection: sqlite3.Connection, batch_id: int, job: FinalJob) -> bool:
    """Dad has seen this job before, perhaps from another search. It keeps its status."""
    found = connection.execute(
        "SELECT 1 FROM jobs WHERE fingerprint = ? OR (canonical_url = ? AND batch_id <> ?)",
        (job.fingerprint, job.canonical_url, batch_id),
    ).fetchone()
    return found is not None


def _insert_job(
    connection: sqlite3.Connection,
    batch_id: int,
    position: int,
    job: FinalJob,
    posting: str,
    now: str,
) -> None:
    job_id = connection.execute(
        "INSERT INTO jobs (batch_id, position, fingerprint, company, title, location, "
        "posting_url, apply_url, canonical_url, source, posted_on, closes_on, salary_text, "
        "description_text, verification_json, fit_score, fit_label, fit_json, notes_json, "
        "resume_json, changes_json, letter_json, created_at, updated_at) "
        "VALUES (:batch_id, :position, :fingerprint, :company, :title, :location, "
        ":posting_url, :apply_url, :canonical_url, :source, :posted_on, :closes_on, "
        ":salary_text, :description, :verification, :score, :label, :fit, :notes, :resume, "
        ":changes, :letter, :now, :now)",
        {
            **job.model_dump(
                mode="json",
                exclude={
                    "verification",
                    "fit",
                    "notes",
                    "resume",
                    "change_reasons",
                    "cover_letter",
                },
            ),
            "batch_id": batch_id,
            "position": position,
            "description": posting,
            "verification": job.verification.model_dump_json(),
            "score": job.fit.score,
            "label": job.fit.label,
            "fit": job.fit.model_dump_json(),
            "notes": job.notes.model_dump_json(),
            "resume": job.resume.model_dump_json(),
            "changes": json.dumps(
                [reason.model_dump(mode="json") for reason in job.change_reasons],
                ensure_ascii=False,
            ),
            "letter": job.cover_letter.model_dump_json() if job.cover_letter else None,
            "now": now,
        },
    ).lastrowid
    connection.execute(
        "INSERT INTO job_events (job_id, kind, new_value, origin, created_at) "
        "SELECT id, 'created', status_id, 'system', created_at FROM jobs WHERE id = ?",
        (job_id,),
    )


def _save_check(
    connection: sqlite3.Connection, check: EmployerCheck, asked_at: str, now: str
) -> None:
    """Remember how a careers page went, unless Dad changed the company in the meantime."""
    if check.result == "skipped":
        return
    connection.execute(
        "UPDATE employers SET last_checked_at = :checked_at, last_result = :result, "
        "adapter = COALESCE(:adapter, adapter), "
        "adapter_config_json = iif(:adapter IS NULL, adapter_config_json, :config), "
        "updated_at = :now WHERE id = :employer_id AND updated_at <= :asked_at",
        {
            **check.model_dump(mode="json", include={"checked_at", "result", "employer_id"}),
            "adapter": check.adapter,
            "config": json.dumps(check.adapter_config, sort_keys=True),
            "asked_at": asked_at,
            "now": now,
        },
    )

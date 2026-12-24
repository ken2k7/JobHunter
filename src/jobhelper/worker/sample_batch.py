"""Development only: send Sam Rivera's search to the worker and print what comes back."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jobhelper import __version__
from jobhelper.shared.exchange import AppExchange, build_request
from jobhelper.shared.models import BatchPayload, BatchResult, FinalJob
from jobhelper.shared.paths import resource_folder


def send_sample_batch(root: Path) -> str:
    def load(name: str) -> Any:
        path = resource_folder("fixtures") / "sample_person" / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    payload = BatchPayload(
        profile=load("profile"),
        preferences=load("preferences"),
        employers=load("employers"),
        known_jobs=[],
    )
    request_id = str(uuid.uuid4())
    AppExchange(root).send(build_request(request_id, "batch", payload, None, datetime.now(UTC)))
    return request_id


def describe_result(root: Path, request_id: str) -> str:
    """A plain-text report for the Helper's terminal."""
    app = AppExchange(root)
    status, package = app.status(request_id), app.result(request_id)
    lines = [f"Job Helper {__version__}, sample data only", f"Request: {request_id}"]
    lines.append(f"State: {status.state if status else 'no answer'}")
    if status and status.error_code:
        lines.append(f"Reason: {status.error_code}. {status.message}")
    if package is None:
        return "\n".join(lines)
    batch = BatchResult.model_validate_json(package.files["batch.json"])
    counts = batch.counts
    lines += [
        f"Found {counts.found}, different {counts.unique}, open {counts.open}, "
        f"selected {counts.selected}",
        f"Removed: {', '.join(f'{name} {number}' for name, number in counts.removed.items())}",
        "",
        batch.summary,
        "",
    ]
    for name in batch.job_files:
        job = FinalJob.model_validate_json(package.files[name])
        lines.append(
            f"{job.fit.score:3} {job.fit.label:8} {job.verification.state:15} "
            f"{job.title}, {job.company}"
        )
        lines += [f"      check: {check}" for check in job.fit.check_first]
    lines += ["", *(f"Not reached: {f.source}. {f.reason}" for f in batch.failed_sources)]
    lines += [f"Note: {warning}" for warning in batch.warnings]
    lines += ["", f"Files: {', '.join(sorted(package.files))}"]
    return "\n".join(lines)

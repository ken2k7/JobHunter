"""Sample jobs to look at before the first search (SPEC.md Section 17.7).

They open in a second window with its own data folder, so they never mix with Dad's real jobs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from jobhelper import __version__
from jobhelper.app.services.importing import import_batch
from jobhelper.shared.exchange import ResultPackage
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    PROTOCOL_VERSION,
    ContactDetails,
    Preferences,
    Profile,
    ResultManifest,
    utc_text,
)
from jobhelper.shared.paths import resource_folder

if TYPE_CHECKING:
    from jobhelper.app.state import AppState

OPTION = "--look-around"
MADE_ON = date(2026, 12, 24)  # The day in the sample files.


def open_tour() -> None:
    """Start a second copy. If one is already open, it comes to the front instead."""
    frozen = bool(getattr(sys, "frozen", False))
    program = [sys.executable] if frozen else [sys.executable, "-m", "jobhelper.app.main"]
    # Without this, a packaged program treats the second copy as a part of itself.
    settings = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([*program, OPTION], env=settings)
    log_event("tour_opened")


def _load(name: str) -> Any:
    return json.loads((resource_folder("fixtures") / name).read_text(encoding="utf-8"))


def _result(now: datetime) -> dict[str, bytes]:
    """Moves the dates to today, so the sample jobs look like a search that just finished."""
    later = now.astimezone().date() - MADE_ON

    def moved(day: str | None) -> str | None:
        return (date.fromisoformat(day) + later).isoformat() if day else None

    files: dict[str, Any] = _load("sample_jobs/result.json")
    for name, content in files.items():
        if name.startswith("jobs/"):
            content["posted_on"] = moved(content["posted_on"])
            content["closes_on"] = moved(content["closes_on"])
            content["verification"]["checked_at"] = utc_text(now - timedelta(minutes=5))
    return {
        name: (content if isinstance(content, str) else json.dumps(content)).encode()
        for name, content in files.items()
    }


def fill_tour(state: AppState) -> None:
    """Sam's profile and one finished search. Only the first time."""
    if state.batches.info().batches:
        return
    state.contacts.save(ContactDetails.model_validate(_load("sample_person/contact.json")))
    state.profiles.save_draft(Profile.model_validate(_load("sample_person/profile.json")))
    state.profiles.approve()
    preferences = Preferences.model_validate(_load("sample_person/preferences.json"))
    state.preferences.save(preferences)
    state.settings.write(setup_complete=True)
    now = state.clock()
    at = utc_text(now)
    request_id = str(uuid.uuid4())
    manifest = ResultManifest(
        protocol_version=PROTOCOL_VERSION,
        request_id=request_id,
        type="batch",
        state="ready",
        created_at=now,
        worker_version=__version__,
        engine="mock",
        files=[],
    )
    with state.db.writing() as connection:
        connection.execute(
            "INSERT INTO requests (id, type, state, created_at, updated_at, finished_at) "
            "VALUES (?, 'batch', 'imported', ?, ?, ?)",
            (request_id, at, at, at),
        )
        connection.execute(
            "INSERT INTO batches (request_id, local_date, day_number, profile_id, "
            "preferences_json, created_at) SELECT ?, ?, 1, id, ?, ? FROM profiles",
            (request_id, now.astimezone().date().isoformat(), preferences.model_dump_json(), at),
        )
        import_batch(connection, request_id, ResultPackage(manifest, _result(now)), at)

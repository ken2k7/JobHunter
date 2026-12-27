"""Companies whose career sites are checked (SPEC.md Section 9.4)."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, StringConstraints, TypeAdapter, ValidationError

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.preferences import PreferenceStore
from jobhelper.app.services.profile import Profiles
from jobhelper.app.services.requests import RequestInfo, Requests
from jobhelper.shared.exchange import ResultPackage
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    Employer,
    EmployerListPayload,
    EmployerListResult,
    WebUrl,
    utc_now,
    utc_text,
)
from jobhelper.shared.privacy import assert_safe_to_send

MAX_EMPLOYERS = 500
CompanyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_WEB_URL: TypeAdapter[str] = TypeAdapter(WebUrl)


class NewEmployer(BaseModel):
    model_config = {"extra": "forbid"}

    name: CompanyName
    careers_url: str = ""


class EmployerChange(BaseModel):
    """Fields that are left out stay as they are."""

    model_config = {"extra": "forbid"}

    name: CompanyName = ""
    careers_url: str = ""
    enabled: bool = True


class EmployersInfo(BaseModel):
    employers: list[Employer]
    request: RequestInfo | None


def same_name(name: str) -> str:
    """Two spellings of one company give the same text."""
    plain = unicodedata.normalize("NFKC", name).casefold()
    return " ".join(re.findall(r"\w+", plain))


def web_address(typed: str) -> str | None:
    """People type "example.com/jobs". Only real web addresses are saved."""
    typed = typed.strip()
    if not typed:
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*:", typed, re.IGNORECASE):
        typed = f"https://{typed}"
    problem = ApiError(
        "invalid_input",
        "This web address doesn't look right. Copy it from your browser.",
        status=422,
        fields=[FieldProblem(path="careers_url", problem="not_a_link")],
    )
    try:
        url = _WEB_URL.validate_python(typed)
        host = urlsplit(url).hostname or ""
    except (ValidationError, ValueError) as error:
        raise problem from error
    if "." not in host.strip("."):
        raise problem
    return url


class Employers:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        profiles: Profiles,
        preferences: PreferenceStore,
        requests: Requests,
        events: EventHub,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._profiles = profiles
        self._preferences = preferences
        self._requests = requests
        self._events = events
        self._clock = clock
        requests.importers["employer_list"] = self._import
        requests.restarts["employer_list"] = lambda _: self._ask()

    def all(self) -> list[Employer]:
        with self._db.reading() as connection:
            return _read(connection)

    def info(self) -> EmployersInfo:
        return EmployersInfo(employers=self.all(), request=self._requests.latest("employer_list"))

    # --- Dad's own changes ----------------------------------------------------------------

    def add(self, new: NewEmployer) -> EmployersInfo:
        employer = Employer(
            id=f"emp_{uuid.uuid4().hex[:12]}",
            name=new.name,
            careers_url=web_address(new.careers_url),
            source="dad",
        )
        assert_safe_to_send({"name": employer.name}, self._contacts.read())
        with self._db.writing() as connection:
            existing = _read(connection)
            _check_name(existing, employer)
            if len(existing) >= MAX_EMPLOYERS:
                raise ApiError("too_many", "This list is full. Remove a company first.", status=409)
            _insert(connection, employer, self._clock())
        return self._changed()

    def change(self, employer_id: str, change: EmployerChange) -> EmployersInfo:
        given = change.model_fields_set
        with self._db.writing() as connection:
            existing = _read(connection)
            employer = _find(existing, employer_id)
            if "enabled" in given:
                employer.enabled = change.enabled
            if "name" in given:
                employer.name = change.name
                assert_safe_to_send({"name": employer.name}, self._contacts.read())
                _check_name(existing, employer)
            if "careers_url" in given and (
                (url := web_address(change.careers_url)) != employer.careers_url
            ):
                # What was learned about the old page is not true for the new one.
                employer.careers_url = url
                employer.adapter, employer.adapter_config = None, {}
                employer.last_checked_at, employer.last_result = None, None
            _update(connection, employer, self._clock())
        return self._changed()

    def remove(self, employer_id: str) -> EmployersInfo:
        with self._db.writing() as connection:
            _find(_read(connection), employer_id)
            connection.execute("DELETE FROM employers WHERE id = ?", (employer_id,))
        return self._changed()

    def _changed(self) -> EmployersInfo:
        self._events.publish("employers")
        return self.info()

    # --- A list from the AI ---------------------------------------------------------------

    def find_more(self) -> EmployersInfo:
        self._ask()
        return self.info()

    def _ask(self) -> RequestInfo:
        profile = self._profiles.info().approved
        if profile is None:
            raise ApiError("no_approved_profile", "Please approve your profile first.", status=409)
        return self._requests.start(
            "employer_list",
            EmployerListPayload(
                profile=profile.data,
                preferences=self._preferences.require(),
                known_employers=[employer.name for employer in self.all()],
            ),
        )

    def _import(self, connection: sqlite3.Connection, _: str, package: ResultPackage) -> None:
        """Add only new companies. Dad's own entries and choices never change."""
        result = EmployerListResult.model_validate_json(package.files["employers.json"])
        existing = _read(connection)
        names = {same_name(employer.name) for employer in existing}
        ids = {employer.id for employer in existing}
        room = MAX_EMPLOYERS - len(existing)
        added = 0
        for employer in result.employers:
            name = same_name(employer.name)
            if added >= room or name in names or employer.id in ids:
                continue
            names.add(name)
            ids.add(employer.id)
            new = employer.model_copy(update={"source": "ai", "enabled": True})
            _insert(connection, new, self._clock())
            added += 1
        log_event("employers_imported", added=added, received=len(result.employers))


def _find(employers: list[Employer], employer_id: str) -> Employer:
    for employer in employers:
        if employer.id == employer_id:
            return employer
    raise ApiError("not_found", "This company is not in your list any more.", status=404)


def _check_name(existing: list[Employer], employer: Employer) -> None:
    name = same_name(employer.name)
    if any(same_name(other.name) == name and other.id != employer.id for other in existing):
        raise ApiError(
            "duplicate",
            "This company is already in your list.",
            status=409,
            fields=[FieldProblem(path="name", problem="duplicate")],
        )


_COLUMNS = (
    "id",
    "name",
    "website",
    "careers_url",
    "country",
    "why",
    "source",
    "adapter",
    "enabled",
    "last_checked_at",
    "last_result",
)


def _read(connection: sqlite3.Connection) -> list[Employer]:
    rows = connection.execute("SELECT * FROM employers ORDER BY name COLLATE NOCASE, id")
    return [
        Employer.model_validate(
            {name: row[name] for name in _COLUMNS}
            | {"adapter_config": json.loads(row["adapter_config_json"])}
        )
        for row in rows
    ]


def _values(employer: Employer, now: datetime) -> dict[str, object]:
    data = employer.model_dump(mode="json", exclude={"adapter_config"})
    config = json.dumps(employer.adapter_config, sort_keys=True)
    return data | {"config": config, "now": utc_text(now)}


def _insert(connection: sqlite3.Connection, employer: Employer, now: datetime) -> None:
    connection.execute(
        "INSERT INTO employers (id, name, website, careers_url, country, why, source, adapter, "
        "adapter_config_json, enabled, last_checked_at, last_result, created_at, updated_at) "
        "VALUES (:id, :name, :website, :careers_url, :country, :why, :source, :adapter, "
        ":config, :enabled, :last_checked_at, :last_result, :now, :now)",
        _values(employer, now),
    )


def _update(connection: sqlite3.Connection, employer: Employer, now: datetime) -> None:
    connection.execute(
        "UPDATE employers SET name = :name, careers_url = :careers_url, adapter = :adapter, "
        "adapter_config_json = :config, enabled = :enabled, last_checked_at = :last_checked_at, "
        "last_result = :last_result, updated_at = :now WHERE id = :id",
        _values(employer, now),
    )

"""Resume, draft profile and approved profile (SPEC.md Section 14.1)."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.layout import (
    RESUME_KEY,
    LayoutInfo,
    Layouts,
    StoredResume,
    stored_resume,
)
from jobhelper.app.services.requests import RequestInfo, Requests
from jobhelper.app.services.resume_text import extract_text, plain_file_name
from jobhelper.app.services.settings import delete_value, read_value, write_value
from jobhelper.shared.exchange import ResultPackage
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    ContactDetails,
    Profile,
    ProfilePayload,
    ProfileResult,
    utc_now,
    utc_text,
)
from jobhelper.shared.paths import safe_name, sha256_file, unique_path, write_atomic
from jobhelper.shared.privacy import assert_safe_to_send, detect_contact_details, redact

QUESTIONS_KEY = "profile_questions"
NO_NAME = "Name not found"


class ResumeInfo(BaseModel):
    file_name: str
    added_at: str


class ProfileVersion(BaseModel):
    version: int
    data: Profile
    approved_at: str | None


class ProfileInfo(BaseModel):
    resume: ResumeInfo | None
    draft: ProfileVersion | None
    approved: ProfileVersion | None
    questions: list[str]  # Things the AI was not sure about. Dad answers by editing.
    request: RequestInfo | None
    layout: LayoutInfo | None  # The look of new resumes. Empty without a file or a profile.


class Preview(BaseModel):
    """Exactly what will be sent. ``sha256`` proves that Dad saw this text."""

    text: str
    sha256: str


class ContactInfo(BaseModel):
    details: ContactDetails | None
    confirmed: bool  # ``False`` when these are only a guess from the resume.
    name_found: bool


class Profiles:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        requests: Requests,
        events: EventHub,
        layouts: Layouts,
        resume_folder: Path,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._requests = requests
        self._events = events
        self._layouts = layouts
        self._folder = resume_folder
        self._clock = clock
        requests.importers["profile"] = self._import

    # --- Reading --------------------------------------------------------------------------

    def info(self) -> ProfileInfo:
        with self._db.reading() as connection:
            resume = stored_resume(connection)
            draft = _version(connection, "draft")
            approved = _version(connection, "approved")
            questions = read_value(connection, QUESTIONS_KEY) or []
        newest = draft or approved
        return ProfileInfo(
            resume=ResumeInfo(file_name=resume.file_name, added_at=resume.added_at)
            if resume
            else None,
            draft=draft,
            approved=approved,
            questions=questions,
            request=self._requests.latest("profile"),
            layout=self._layouts.info(newest.data if newest else None),
        )

    def contact(self) -> ContactInfo:
        """Saved details, or a first guess from the resume for Dad to correct."""
        saved = self._contacts.read()
        if saved is not None:
            return ContactInfo(details=saved, confirmed=True, name_found=True)
        with self._db.reading() as connection:
            resume = stored_resume(connection)
        if resume is None:
            return ContactInfo(details=None, confirmed=False, name_found=False)
        guess = detect_contact_details(resume.text)
        return ContactInfo(details=guess, confirmed=False, name_found=guess.full_name != NO_NAME)

    # --- Resume ---------------------------------------------------------------------------

    def upload(self, name: str, data: bytes) -> ProfileInfo:
        """Keep a copy of the original file and read its text here."""
        name = plain_file_name(name)
        text = extract_text(name, data)
        copy = self._keep_copy(name, data)
        stored = StoredResume(file_name=copy.name, text=text, added_at=utc_text(self._clock()))
        with self._db.writing() as connection:
            write_value(connection, RESUME_KEY, stored.model_dump())
        log_event("resume_added", kind=copy.suffix.lstrip("."), size=len(data))
        self._events.publish("profile")
        self._events.publish("contact")
        return self.info()

    def _keep_copy(self, name: str, data: bytes) -> Path:
        original = Path(name)
        stem = safe_name(original.stem, 80, "Resume")
        suffix = original.suffix.lower() if original.suffix.isascii() else ""
        self._folder.mkdir(parents=True, exist_ok=True)
        wanted = hashlib.sha256(data).hexdigest()
        for existing in sorted(self._folder.glob(f"*{suffix}")):
            if (
                existing.is_file()
                and existing.stat().st_size == len(data)
                and sha256_file(existing) == wanted
            ):
                return existing  # The same file again, for example after pressing Back.
        copy = unique_path(self._folder, stem, suffix)
        write_atomic(copy, data)
        return copy

    def preview(self) -> Preview:
        with self._db.reading() as connection:
            resume = stored_resume(connection)
        if resume is None:
            raise ApiError("no_resume", "Please choose your resume first.", status=409)
        contact = self._contacts.require()
        text = redact(resume.text, contact)
        assert_safe_to_send({"resume_text": text}, contact)
        return Preview(text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())

    def extract(self, confirmed_sha256: str) -> RequestInfo:
        """Send the text that Dad confirmed, and nothing else."""
        preview = self.preview()
        if preview.sha256 != confirmed_sha256:
            raise ApiError(
                "text_changed", "The text has changed. Please read it again.", status=409
            )
        return self._requests.start("profile", ProfilePayload(resume_text=preview.text))

    def _import(self, connection: sqlite3.Connection, _: str, package: ResultPackage) -> None:
        result = ProfileResult.model_validate_json(package.files["profile.json"])
        resume = stored_resume(connection)
        connection.execute("DELETE FROM profiles WHERE state = 'draft'")
        self._add_draft(connection, result.profile, resume.file_name if resume else None)
        write_value(connection, QUESTIONS_KEY, result.questions_for_review)

    # --- Draft and approval ---------------------------------------------------------------

    def _add_draft(
        self, connection: sqlite3.Connection, profile: Profile, source: str | None
    ) -> None:
        connection.execute(
            "INSERT INTO profiles (version, data_json, source_file, state, created_at) "
            "SELECT COALESCE(MAX(version), 0) + 1, ?, ?, 'draft', ? FROM profiles",
            (profile.model_dump_json(), source, utc_text(self._clock())),
        )

    def save_draft(self, profile: Profile) -> ProfileInfo:
        """Editing an approved profile starts a new version. Old jobs keep their old one."""
        with self._db.writing() as connection:
            changed = connection.execute(
                "UPDATE profiles SET data_json = ? WHERE state = 'draft'",
                (profile.model_dump_json(),),
            ).rowcount
            if not changed:
                approved = connection.execute(
                    "SELECT source_file FROM profiles WHERE state = 'approved'"
                ).fetchone()
                self._add_draft(connection, profile, approved["source_file"] if approved else None)
        self._events.publish("profile")
        return self.info()

    def discard_draft(self) -> ProfileInfo:
        """Go back to the approved profile. Without one, the draft is all there is."""
        with self._db.writing() as connection:
            if _version(connection, "approved") is None:
                raise ApiError("no_approved_profile", "There is no approved profile.", status=409)
            connection.execute("DELETE FROM profiles WHERE state = 'draft'")
            delete_value(connection, QUESTIONS_KEY)
        self._events.publish("profile")
        return self.info()

    def approve(self) -> ProfileInfo:
        contact = self._contacts.require()
        with self._db.writing() as connection:
            draft = _version(connection, "draft")
            if draft is None:
                raise ApiError("no_draft", "There is nothing to approve.", status=409)
            # Approved facts are sent for every search, so check them now, with the fields.
            assert_safe_to_send(draft.data, contact)
            connection.execute("UPDATE profiles SET state = 'replaced' WHERE state = 'approved'")
            connection.execute(
                "UPDATE profiles SET state = 'approved', approved_at = ? WHERE state = 'draft'",
                (utc_text(self._clock()),),
            )
            delete_value(connection, QUESTIONS_KEY)
        log_event("profile_approved", version=draft.version)
        self._events.publish("profile")
        return self.info()


def _version(
    connection: sqlite3.Connection, state: Literal["draft", "approved"]
) -> ProfileVersion | None:
    row = connection.execute(
        "SELECT version, data_json, approved_at FROM profiles WHERE state = ? "
        "ORDER BY version DESC",
        (state,),
    ).fetchone()
    if row is None:
        return None
    return ProfileVersion(
        version=row["version"],
        data=Profile.model_validate_json(row["data_json"]),
        approved_at=row["approved_at"],
    )

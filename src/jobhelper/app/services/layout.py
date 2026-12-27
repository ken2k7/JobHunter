"""Dad's own resume file, and whether new resumes can keep its look (SPEC.md Section 14.3)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.documents.own_layout import LayoutError, LayoutProblem, OwnLayout
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.resume_text import extract_text
from jobhelper.app.services.settings import read_value
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import ContactDetails, Profile

RESUME_KEY = "resume"
NOT_WORD = LayoutProblem(kind="not_word", name="")
NOT_READABLE = LayoutProblem(kind="not_readable", name="")
_REMEMBERED = 8


class StoredResume(BaseModel):
    file_name: str
    text: str
    added_at: str


class LayoutInfo(BaseModel):
    """``problems`` say why new resumes get the layout of Job Helper instead of Dad's own."""

    is_own: bool
    problems: list[LayoutProblem]
    not_found: list[str]  # In the profile, but not in the file.
    not_in_profile: list[str]  # In the file, but not in the profile. These lines always stay.


def stored_resume(connection: sqlite3.Connection) -> StoredResume | None:
    saved = read_value(connection, RESUME_KEY)
    return StoredResume.model_validate(saved) if saved else None


class Layouts:
    def __init__(self, db: Database, contacts: Contacts, folder: Path) -> None:
        self._db = db
        self._contacts = contacts
        self._folder = folder
        self._known: dict[tuple[str, ...], OwnLayout | LayoutError] = {}

    def info(self, profile: Profile | None) -> LayoutInfo | None:
        """``None`` as long as there is nothing to compare."""
        if profile is None:
            with self._db.reading() as connection:
                resume = stored_resume(connection)
            if resume is None or _is_word(resume.file_name):
                return None
            return _not_used([NOT_WORD])
        try:
            layout = self.find(profile)
        except LayoutError as error:
            return _not_used(error.problems)
        if layout is None:
            return None
        return LayoutInfo(
            is_own=True,
            problems=[],
            not_found=layout.not_found,
            not_in_profile=layout.not_in_profile,
        )

    def has_word_file(self) -> bool:
        with self._db.reading() as connection:
            resume = stored_resume(connection)
        return resume is not None and _is_word(resume.file_name)

    def find(self, profile: Profile, older: str | None = None) -> OwnLayout | None:
        """Dad's newest file, or else the one that this profile was read from.

        ``LayoutError`` says why his newest file cannot be used.
        """
        contact = self._contacts.read()
        with self._db.reading() as connection:
            resume = stored_resume(connection)
        if resume is None or contact is None:
            return None
        newest = self._open(resume.file_name, profile, contact)
        if isinstance(newest, LayoutError) and older and older != resume.file_name:
            other = self._open(older, profile, contact)
            if isinstance(other, OwnLayout):
                return other
        if isinstance(newest, LayoutError):
            raise newest
        return newest

    def _open(
        self, name: str, profile: Profile, contact: ContactDetails
    ) -> OwnLayout | LayoutError:
        if not _is_word(name):
            return LayoutError([NOT_WORD])
        file = self._folder / name
        try:
            changed = str(file.stat().st_mtime_ns)
            key = (name, changed, profile.model_dump_json(), contact.model_dump_json())
            layout = self._known.get(key) or _layout(file, profile, contact)
        except OSError as error:  # The file is not there just now.
            log_event("own_layout_failed", error=error)
            return LayoutError([NOT_READABLE])
        if key not in self._known:
            if len(self._known) >= _REMEMBERED:
                self._known.clear()
            self._known[key] = layout
        return layout


def _not_used(problems: list[LayoutProblem]) -> LayoutInfo:
    return LayoutInfo(is_own=False, problems=problems, not_found=[], not_in_profile=[])


def _is_word(name: str) -> bool:
    return name.lower().endswith(".docx")


def _layout(file: Path, profile: Profile, contact: ContactDetails) -> OwnLayout | LayoutError:
    try:
        layout = OwnLayout(file, extract_text(file.name, file.read_bytes()), profile, contact)
    except LayoutError as error:
        log_event("own_layout_not_used", problems=str(error))
        return error
    except OSError:
        raise
    except Exception as error:  # Word files can be strange. Job Helper has a layout of its own.
        log_event("own_layout_failed", error=error)
        return LayoutError([NOT_READABLE])
    log_event("own_layout_used", not_found=len(layout.not_found))
    return layout

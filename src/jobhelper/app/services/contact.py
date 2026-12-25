"""Dad's own contact details. They never leave this laptop (SPEC.md Section 9.1)."""

from __future__ import annotations

import re

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.shared.logging import set_private_details
from jobhelper.shared.models import ContactDetails, utc_now, utc_text

_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@.]+$")
FEWEST_PHONE_DIGITS = 7


def check_contact(contact: ContactDetails) -> None:
    """The privacy guard searches for these values, so a wrong one would protect nothing."""
    problems = []
    if contact.email and not _EMAIL.match(contact.email):
        problems.append(FieldProblem(path="email", problem="not_an_email"))
    if contact.phone and sum(c.isdigit() for c in contact.phone) < FEWEST_PHONE_DIGITS:
        problems.append(FieldProblem(path="phone", problem="not_a_phone"))
    if problems:
        raise ApiError(
            "invalid_input", "Please check the marked details.", status=422, fields=problems
        )


class Contacts:
    def __init__(self, db: Database) -> None:
        self._db = db

    def read(self) -> ContactDetails | None:
        with self._db.reading() as connection:
            row = connection.execute("SELECT data_json FROM contact_details").fetchone()
        return ContactDetails.model_validate_json(row["data_json"]) if row else None

    def require(self) -> ContactDetails:
        contact = self.read()
        if contact is None:
            raise ApiError("no_contact", "Please check your contact details first.", status=409)
        return contact

    def save(self, contact: ContactDetails) -> None:
        check_contact(contact)
        with self._db.writing() as connection:
            connection.execute(
                "INSERT INTO contact_details (id, data_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET data_json = excluded.data_json, "
                "updated_at = excluded.updated_at",
                (contact.model_dump_json(), utc_text(utc_now())),
            )
        set_private_details(contact)

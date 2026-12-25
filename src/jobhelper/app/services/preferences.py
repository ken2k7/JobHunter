"""What Dad is looking for (SPEC.md Section 9.3)."""

from __future__ import annotations

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError
from jobhelper.app.services.contact import Contacts
from jobhelper.shared.models import Preferences, utc_now, utc_text
from jobhelper.shared.privacy import assert_safe_to_send


class PreferenceStore:
    def __init__(self, db: Database, contacts: Contacts) -> None:
        self._db = db
        self._contacts = contacts

    def read(self) -> Preferences | None:
        with self._db.reading() as connection:
            row = connection.execute("SELECT data_json FROM preferences").fetchone()
        return Preferences.model_validate_json(row["data_json"]) if row else None

    def require(self) -> Preferences:
        preferences = self.read()
        if preferences is None:
            raise ApiError("no_preferences", "Please say what you are looking for.", status=409)
        return preferences

    def save(self, preferences: Preferences) -> None:
        # These go with every search. Say so now, beside the field, and not in the middle of one.
        assert_safe_to_send(preferences, self._contacts.read())
        with self._db.writing() as connection:
            connection.execute(
                "INSERT INTO preferences (id, data_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET data_json = excluded.data_json, "
                "updated_at = excluded.updated_at",
                (preferences.model_dump_json(), utc_text(utc_now())),
            )

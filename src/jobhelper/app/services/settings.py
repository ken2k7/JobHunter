"""Settings that can be changed inside the app. Each one is a row in the database."""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from jobhelper.app.db.store import Database
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now, utc_text

TextSize = Literal["normal", "large", "extra_large"]
SetupStep = Literal[
    "welcome",
    "claude",
    "folder",
    "resume",
    "contact",
    "preview",
    "profile",
    "looking_for",
    "companies",
    "chat",
    "ready",
]
# Written when a backup is restored (Section 20).
RESTORED_FROM, EXCEL_IS_NEWER = "restored_from", "excel_is_newer"
Money = Annotated[float, Field(ge=0, le=1000)]  # QAR for one month.
HelperName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]


class WindowPlace(BaseModel):
    x: int
    y: int
    width: int
    height: int
    maximized: bool = False


class StoredSettings(BaseModel):
    text_size: TextSize = "large"
    helper_name: HelperName = ""  # Empty means "the Helper".
    exchange_folder: str = ""
    setup_step: SetupStep = "welcome"
    setup_complete: bool = False
    seen_batch: int = 0  # Dad closed the message about this search.
    restored_from: str = ""  # When the backup was made, until Dad has read the message.
    window: WindowPlace | None = None
    # ``None`` means the value in config.toml.
    chat_warning_qar: Money | None = None
    chat_stop_qar: Money | None = None
    chat_free_tier: bool | None = None
    chat_model: str = ""
    claude_updated_at: str = ""
    update_checked_at: str = ""
    update_version: str = ""  # The newest one that can be downloaded.


class SettingsChange(BaseModel):
    """What the interface may change. Fields that are left out stay as they are."""

    model_config = {"extra": "forbid"}

    text_size: TextSize = Field(default="large")
    helper_name: HelperName = ""
    setup_step: SetupStep = "welcome"
    setup_complete: bool = False
    seen_batch: int = Field(default=0, ge=0)
    restored_from: Literal[""] = ""  # Dad has read the message.
    chat_warning_qar: Money = 0
    chat_stop_qar: Money = 0
    chat_free_tier: bool = False
    chat_model: str = ""


def write_value(connection: sqlite3.Connection, key: str, value: Any) -> None:
    connection.execute(
        "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json, "
        "updated_at = excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), utc_text(utc_now())),
    )


def read_value(connection: sqlite3.Connection, key: str) -> Any:
    row = connection.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value_json"]) if row else None


def delete_value(connection: sqlite3.Connection, key: str) -> None:
    connection.execute("DELETE FROM settings WHERE key = ?", (key,))


class Settings:
    def __init__(self, db: Database) -> None:
        self._db = db

    def read(self) -> StoredSettings:
        with self._db.reading() as connection:
            rows = connection.execute("SELECT key, value_json FROM settings").fetchall()
        known = {
            row["key"]: json.loads(row["value_json"])
            for row in rows
            if row["key"] in StoredSettings.model_fields
        }
        try:
            return StoredSettings.model_validate(known)
        except ValidationError as error:
            # One bad value must not stop the app from opening.
            bad = {str(item["loc"][0]) for item in error.errors()}
            log_event("settings_ignored", count=len(bad))
            return StoredSettings.model_validate({k: v for k, v in known.items() if k not in bad})

    def write(self, **changes: Any) -> StoredSettings:
        """Check the values, then save only the ones that were given."""
        StoredSettings.model_validate(self.read().model_dump() | changes)
        with self._db.writing() as connection:
            for key, value in changes.items():
                write_value(connection, key, value)
        return self.read()

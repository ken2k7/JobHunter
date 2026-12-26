"""Names and colours for the state of a job (SPEC.md Section 10.3)."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.shared.logging import log_event

Color = Literal["blue", "amber", "teal", "purple", "green", "red", "grey"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
MAX_STATUSES = 30


class Status(BaseModel):
    id: str
    label: str
    color: Color
    is_builtin: bool
    is_archived: bool  # Not offered any more. Jobs that have it keep it.
    job_count: int


class NewStatus(BaseModel):
    model_config = {"extra": "forbid"}

    label: Label
    color: Color = "grey"


class StatusChange(BaseModel):
    """Fields that are left out stay as they are."""

    model_config = {"extra": "forbid"}

    label: Label = "-"
    color: Color = "grey"
    is_archived: bool = False
    position: int = Field(default=0, ge=0)  # The new place in the list, counted from 0.


def read_statuses(connection: sqlite3.Connection) -> list[Status]:
    rows = connection.execute(
        "SELECT *, (SELECT COUNT(*) FROM jobs WHERE status_id = statuses.id) AS job_count "
        "FROM statuses ORDER BY sort_order, label"
    )
    return [Status.model_validate(dict(row)) for row in rows]


class Statuses:
    def __init__(self, db: Database) -> None:
        self._db = db

    def all(self) -> list[Status]:
        with self._db.reading() as connection:
            return read_statuses(connection)

    def add(self, new: NewStatus) -> list[Status]:
        with self._db.writing() as connection:
            existing = read_statuses(connection)
            _check_label(existing, new.label)
            if len(existing) >= MAX_STATUSES:
                raise ApiError("too_many", "There are enough statuses already.", status=409)
            connection.execute(
                "INSERT INTO statuses (id, label, color, sort_order) VALUES (?, ?, ?, ?)",
                (f"custom_{uuid.uuid4().hex[:8]}", new.label, new.color, len(existing) + 1),
            )
            _save_order(connection, [status.id for status in read_statuses(connection)])
        log_event("status_added", color=new.color)
        return self.all()

    def change(self, status_id: str, change: StatusChange) -> list[Status]:
        given = change.model_fields_set
        with self._db.writing() as connection:
            existing = read_statuses(connection)
            status = next((s for s in existing if s.id == status_id), None)
            if status is None:
                raise ApiError("not_found", "This status doesn't exist any more.", status=404)
            if status.is_builtin:
                raise ApiError("builtin", "This status can't be changed.", status=409)
            if "label" in given:
                _check_label([s for s in existing if s.id != status_id], change.label)
                status.label = change.label
            if "color" in given:
                status.color = change.color
            if "is_archived" in given:
                status.is_archived = change.is_archived
            connection.execute(
                "UPDATE statuses SET label = ?, color = ?, is_archived = ? WHERE id = ?",
                (status.label, status.color, status.is_archived, status_id),
            )
            if "position" in given:
                others = [s.id for s in existing if s.id != status_id]
                others.insert(change.position, status_id)
                _save_order(connection, others)
        return self.all()


def _save_order(connection: sqlite3.Connection, ids: list[str]) -> None:
    connection.executemany(
        "UPDATE statuses SET sort_order = ? WHERE id = ?",
        [(number, status_id) for number, status_id in enumerate(ids, start=1)],
    )


def _check_label(others: list[Status], label: str) -> None:
    if any(other.label.casefold() == label.casefold() for other in others):
        raise ApiError(
            "duplicate",
            "You already have a status with this name.",
            status=409,
            fields=[FieldProblem(path="label", problem="duplicate_status")],
        )

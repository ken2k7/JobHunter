"""Sends work to the Helper's laptop and imports the results (SPEC.md Sections 4.4 and 8).

Each request is one row. ``poll`` can stop at any point and run again: a result is imported
in one transaction, and only while the request is still waiting for it.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta

from pydantic import BaseModel, ValidationError

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError
from jobhelper.app.events import EventHub, Topic
from jobhelper.app.services.connection import Connection
from jobhelper.app.services.contact import Contacts
from jobhelper.shared.exchange import (
    AppExchange,
    ExchangeError,
    InvalidResultError,
    ResultPackage,
    build_request,
)
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    ProgressCounts,
    RequestState,
    RequestType,
    StatusFile,
    utc_now,
    utc_text,
)

# A sync program may still be writing the ZIP, so a problem must last before anyone acts.
ASK_AGAIN_AFTER = timedelta(minutes=2)
GIVE_UP_AFTER = timedelta(minutes=20)
SETTLE_FOR = timedelta(days=10)  # Shorter than the 14 days that files are kept.

TOPICS: dict[RequestType, Topic] = {
    "profile": "profile",
    "employer_list": "employers",
    "batch": "requests",
}
#: Saves a result. It runs inside the transaction that also marks the request as imported.
Importer = Callable[[sqlite3.Connection, str, ResultPackage], None]


class RequestInfo(BaseModel):
    id: str
    type: RequestType
    state: RequestState
    active: bool
    message: str
    stage_number: int | None
    stage_count: int | None
    counts: ProgressCounts
    warnings: list[str]
    error_code: str | None
    error_message: str | None
    created_at: str
    finished_at: str | None


class _Progress(BaseModel):
    message: str = ""
    counts: ProgressCounts = ProgressCounts()
    warnings: list[str] = []


class _NoLongerWaitingError(Exception):
    """Dad cancelled while the result was being read."""


def _info(row: sqlite3.Row) -> RequestInfo:
    progress = _Progress.model_validate_json(row["progress_json"])
    return RequestInfo(
        id=row["id"],
        type=row["type"],
        state=row["state"],
        active=row["finished_at"] is None,
        message=progress.message,
        stage_number=row["stage_number"],
        stage_count=row["stage_count"],
        counts=progress.counts,
        warnings=progress.warnings,
        error_code=row["error_code"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        finished_at=row["finished_at"],
    )


class Requests:
    def __init__(
        self,
        db: Database,
        connection: Connection,
        contacts: Contacts,
        events: EventHub,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._connection = connection
        self._contacts = contacts
        self._events = events
        self._clock = clock
        self.importers: dict[RequestType, Importer] = {}
        self._problem_since: dict[str, datetime] = {}
        self._settled: set[str] = set()

    # --- Reading --------------------------------------------------------------------------

    def latest(self, kind: RequestType) -> RequestInfo | None:
        with self._db.reading() as connection:
            row = connection.execute(
                "SELECT * FROM requests WHERE type = ? ORDER BY created_at DESC, rowid DESC",
                (kind,),
            ).fetchone()
        return _info(row) if row else None

    def get(self, request_id: str) -> RequestInfo:
        with self._db.reading() as connection:
            row = connection.execute(
                "SELECT * FROM requests WHERE id = ?", (request_id,)
            ).fetchone()
        if row is None:
            raise ApiError("not_found", "This request doesn't exist.", status=404)
        return _info(row)

    # --- Starting and cancelling ----------------------------------------------------------

    def start(self, kind: RequestType, payload: BaseModel) -> RequestInfo:
        """Save the request here and in the shared folder. Both happen, or neither."""
        exchange = self._connection.require()
        request = build_request(
            str(uuid.uuid4()), kind, payload, self._contacts.require(), self._clock()
        )
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            waiting = connection.execute(
                "SELECT 1 FROM requests WHERE type = ? AND finished_at IS NULL",
                (kind,),
            ).fetchone()
            if waiting:
                raise ApiError("already_running", "This is already in progress.", status=409)
            connection.execute(
                "INSERT INTO requests (id, type, state, created_at, updated_at) "
                "VALUES (?, ?, 'queued', ?, ?)",
                (request.request_id, kind, now, now),
            )
            try:
                exchange.send(request)
            except OSError as error:
                raise ExchangeError(
                    "folder_not_writable", "Job Helper can't save files in the shared folder"
                ) from error
        log_event("request_sent", request_id=request.request_id, type=kind)
        self._changed(kind)
        return self.get(request.request_id)

    def cancel(self, request_id: str) -> RequestInfo:
        """Stops here at once, also when the Helper's laptop is off and can't answer."""
        info = self.get(request_id)
        if self._finish(request_id, "cancelled"):
            log_event("request_cancelled", request_id=request_id)
            exchange = self._connection.exchange()
            if exchange is not None:
                with suppress(OSError):  # ``poll`` tries again.
                    self._settle(exchange, request_id, "cancelled")
            self._changed(info.type)
        return self.get(request_id)

    def _finish(
        self, request_id: str, state: RequestState, code: str | None = None, message: str = ""
    ) -> bool:
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            changed = connection.execute(
                "UPDATE requests SET state = ?, error_code = ?, error_message = ?, "
                "updated_at = ?, finished_at = ? "
                "WHERE id = ? AND finished_at IS NULL",
                (state, code, message or None, now, now, request_id),
            ).rowcount
        return bool(changed)

    def _changed(self, kind: RequestType) -> None:
        self._events.publish("requests")
        if TOPICS[kind] != "requests":
            self._events.publish(TOPICS[kind])

    # --- Following the work ---------------------------------------------------------------

    def poll(self) -> None:
        """Look at the shared folder once. Called every few seconds."""
        exchange = self._connection.exchange()
        if exchange is None or not exchange.root.is_dir():
            return
        oldest = utc_text(self._clock() - SETTLE_FOR)
        with self._db.reading() as connection:
            active = connection.execute(
                "SELECT id, type FROM requests WHERE finished_at IS NULL"
            ).fetchall()
            finished = connection.execute(
                "SELECT id, state FROM requests WHERE finished_at > ?", (oldest,)
            ).fetchall()
        for row in active:
            try:
                self._follow(exchange, row["id"], row["type"])
            except (OSError, ExchangeError) as error:
                log_event("request_not_followed", request_id=row["id"], error=error)
        for row in finished:
            if row["id"] not in self._settled:
                try:
                    self._settle(exchange, row["id"], row["state"])
                except OSError as error:
                    log_event("request_not_settled", request_id=row["id"], error=error)

    def _follow(self, exchange: AppExchange, request_id: str, kind: RequestType) -> None:
        status = exchange.status(request_id)
        if status is None:
            return
        if status.state in ("failed", "cancelled"):
            self._save_status(request_id, status)
            if self._finish(request_id, status.state, status.error_code, status.message):
                self._changed(kind)
                self._settle(exchange, request_id, status.state)
            return
        if self._save_status(request_id, status):
            self._changed(kind)
        if status.state in ("ready", "partial") and kind in self.importers:
            self._take_result(exchange, request_id, kind)

    def _save_status(self, request_id: str, status: StatusFile) -> bool:
        progress = _Progress(
            message=status.message, counts=status.counts, warnings=status.warnings
        ).model_dump_json()
        state = "running" if status.state in ("failed", "cancelled") else status.state
        new = (state, status.stage, status.stage_number, status.stage_count, progress)
        with self._db.writing() as connection:
            changed = connection.execute(
                "UPDATE requests SET state = ?1, stage = ?2, stage_number = ?3, "
                "stage_count = ?4, progress_json = ?5, updated_at = ?6 "
                "WHERE id = ?7 AND finished_at IS NULL AND (state, stage, stage_number, "
                "stage_count, progress_json) IS NOT (?1, ?2, ?3, ?4, ?5)",
                (*new, utc_text(self._clock()), request_id),
            ).rowcount
        return bool(changed)

    # --- Importing ------------------------------------------------------------------------

    def _take_result(self, exchange: AppExchange, request_id: str, kind: RequestType) -> None:
        try:
            package = exchange.result(request_id)
            if package is None:
                return  # Not synced yet.
            self._import(request_id, kind, package)
        except _NoLongerWaitingError:
            return
        except InvalidResultError as error:
            self._bad_result(exchange, request_id, kind, error.code)
            return
        except (ValidationError, KeyError, UnicodeDecodeError) as error:
            log_event("result_not_valid", request_id=request_id, error=error)
            self._bad_result(exchange, request_id, kind, "bad_content")
            return
        self._problem_since.pop(request_id, None)
        log_event("result_imported", request_id=request_id, type=kind)
        self._changed(kind)
        self._settle(exchange, request_id, "imported")

    def _import(self, request_id: str, kind: RequestType, package: ResultPackage) -> None:
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            waiting = connection.execute(
                "UPDATE requests SET state = 'imported', updated_at = ?, finished_at = ? "
                "WHERE id = ? AND finished_at IS NULL",
                (now, now, request_id),
            ).rowcount
            if not waiting:
                raise _NoLongerWaitingError
            self.importers[kind](connection, request_id, package)

    def _bad_result(
        self, exchange: AppExchange, request_id: str, kind: RequestType, code: str
    ) -> None:
        now = self._clock()
        waited = now - self._problem_since.setdefault(request_id, now)
        if waited >= ASK_AGAIN_AFTER and exchange.acknowledgement(request_id) is None:
            log_event("result_refused", request_id=request_id, code=code)
            exchange.acknowledge(request_id, "repackage")
        elif waited >= GIVE_UP_AFTER and self._finish(
            request_id, "failed", "bad_result", "The result could not be opened."
        ):
            log_event("result_given_up", request_id=request_id, code=code)
            self._changed(kind)
            self._settle(exchange, request_id, "failed")

    def _settle(self, exchange: AppExchange, request_id: str, state: RequestState) -> None:
        """Tell the other laptop that this request is over, so its files can be deleted."""
        if state == "cancelled":
            exchange.cancel(request_id)
        exchange.acknowledge(request_id)
        self._settled.add(request_id)

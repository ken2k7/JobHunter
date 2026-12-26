"""One chat for each job (SPEC.md Section 18). The words themselves are never logged."""

from __future__ import annotations

import base64
import binascii
import sqlite3
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from jobhelper.app.chat.checks import Restorer, find_secrets
from jobhelper.app.chat.context import RECENT_MESSAGES, ChatFacts, build_request
from jobhelper.app.chat.images import prepare_image
from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.statuses import read_statuses
from jobhelper.shared.engines.base import (
    CancelToken,
    ChatEngine,
    ChatRequest,
    ChatTurn,
    EngineError,
    EngineErrorCode,
)
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    ContactDetails,
    Fit,
    Profile,
    TailoredResume,
    utc_now,
    utc_text,
)
from jobhelper.shared.privacy import restore_placeholders

MessageState = Literal["complete", "stopped", "failed"]
LONGEST_QUESTION = 4_000


class ChatMessage(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    text: str
    had_image: bool
    state: MessageState
    created_at: str


class ChatInfo(BaseModel):
    job_id: int
    company: str
    title: str
    posting_url: str
    is_connected: bool
    is_answering: bool
    messages: list[ChatMessage]


class NewMessage(BaseModel):
    model_config = {"extra": "forbid"}

    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=LONGEST_QUESTION)] = ""
    image: str | None = None  # The file as Base64.
    is_checked: bool = False  # Dad looked at the warning and wants to send it like this.
    again: bool = False  # Answer the last question once more, without a new one.


class ChatPiece(BaseModel):
    """Part of an answer. The last piece is always "done" or "failed"."""

    kind: Literal["text", "done", "failed"]
    text: str = ""
    code: EngineErrorCode | None = None


@dataclass(frozen=True)
class Question:
    """Checked and saved. Only the answer is missing."""

    job_id: int
    chat_id: int
    request: ChatRequest
    engine: ChatEngine
    contact: ContactDetails | None
    stop: CancelToken


class Chats:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        engine: Callable[[], ChatEngine | None],
        is_connected: Callable[[], bool],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._engine = engine
        self._is_connected = is_connected
        self._clock = clock
        self._lock = threading.Lock()
        self._answering: dict[int, CancelToken] = {}

    # --- Reading --------------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Does not load the engine, because every screen asks this at the start."""
        return self._is_connected()

    def read(self, job_id: int) -> ChatInfo:
        contact = self._contacts.read()
        with self._db.reading() as connection:
            job = _find(connection, job_id)
            rows = _messages(connection, job_id)
        return ChatInfo(
            job_id=job_id,
            company=job["company"],
            title=job["title"],
            posting_url=job["posting_url"],
            is_connected=self.is_connected(),
            is_answering=job_id in self._answering,
            messages=[_message(row, contact) for row in rows],
        )

    def title(self, job_id: int) -> str:
        with self._db.reading() as connection:
            job = _find(connection, job_id)
        return f"Ask about: {job['title']} at {job['company']}"

    # --- Asking ---------------------------------------------------------------------------

    def ask(self, job_id: int, new: NewMessage) -> Question:
        """Every reason to refuse is found here, before the answer starts."""
        stop = CancelToken()
        with self._lock:
            if job_id in self._answering:
                raise ApiError("busy", "Wait for the answer, or press Stop.", status=409)
            self._answering[job_id] = stop
        try:
            return self._prepare(job_id, new, stop)
        except BaseException:
            self._forget(job_id, stop)
            raise

    def release(self, question: Question) -> None:
        """Also needed when the window was closed before the answer started."""
        self._forget(question.job_id, question.stop)

    def _forget(self, job_id: int, stop: CancelToken) -> None:
        with self._lock:
            if self._answering.get(job_id) is stop:
                del self._answering[job_id]

    def _prepare(self, job_id: int, new: NewMessage, stop: CancelToken) -> Question:
        engine = self._engine()
        if engine is None:
            raise ApiError("chat_not_connected", "Chat isn't connected.", status=409)
        image = prepare_image(_decode(new.image)) if new.image else None
        contact = self._contacts.read()
        with self._db.writing() as connection:
            job = _find(connection, job_id)
            rows = _messages(connection, job_id)
            if new.again:
                question = _question_to_repeat(connection, rows, has_image=image is not None)
                text, rows = question["content"], [r for r in rows if r["id"] < question["id"]]
            else:
                text = new.text
                if not text and image is None:
                    raise ApiError("invalid_input", "Please type your question.", status=422)
            if not (new.is_checked or new.again) and (found := find_secrets(text)):
                raise ApiError(
                    "looks_private",
                    "This looks private. Please check it before you send it.",
                    status=422,
                    fields=[FieldProblem(path="text", problem=kind) for kind in found],
                )
            # A failed answer has no words that could help the next one.
            recent = [
                ChatTurn(role=row["role"], text=row["content"]) for row in rows if row["content"]
            ]
            request = build_request(
                _facts(connection, job), text, image, recent[-RECENT_MESSAGES:], contact
            )
            now = utc_text(self._clock())
            chat_id = _chat(connection, job_id, now)
            if not new.again:
                _add(connection, chat_id, "user", text, "complete", now, image is not None)
        return Question(job_id, chat_id, request, engine, contact, stop)

    async def answer(self, question: Question) -> AsyncGenerator[ChatPiece]:
        """Whatever happens, the words that arrived are saved."""
        words: list[str] = []
        restorer = Restorer(question.contact)
        state: MessageState = "stopped"  # Also when the window is closed in the middle.
        code: EngineErrorCode | None = None
        try:
            stream = question.engine.stream(question.request, question.stop)
            async with aclosing(stream) as events:  # type: ignore[type-var]
                async for event in events:
                    if event.kind == "text" and event.text:
                        words.append(event.text)
                        if text := restorer.add(event.text):
                            yield ChatPiece(kind="text", text=text)
            if text := restorer.end():
                yield ChatPiece(kind="text", text=text)
            state = "complete"
        except EngineError as error:
            if error.code != "cancelled":
                state, code = "failed", error.code
        except Exception as error:
            log_event("chat_failed", error=error)
            state, code = "failed", "unknown"
        finally:
            self.release(question)
            self._save(question.chat_id, "".join(words).strip(), state)
            log_event("chat_answered", state=state, code=code)
        yield ChatPiece(kind="failed", code=code) if code else ChatPiece(kind="done")

    def _save(self, chat_id: int, text: str, state: MessageState) -> None:
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            # Dad can clear the chat while the answer still arrives.
            if connection.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                _add(connection, chat_id, "assistant", text, state, now)

    def stop(self, job_id: int) -> None:
        if token := self._answering.get(job_id):
            token.cancel()

    def stop_all(self) -> None:
        for token in list(self._answering.values()):
            token.cancel()

    def clear(self, job_id: int) -> ChatInfo:
        self.stop(job_id)
        with self._db.writing() as connection:
            _find(connection, job_id)
            connection.execute("DELETE FROM chats WHERE job_id = ?", (job_id,))
        return self.read(job_id)


def _find(connection: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT jobs.*, profiles.data_json AS profile_json FROM jobs "
        "JOIN batches ON batches.id = jobs.batch_id "
        "JOIN profiles ON profiles.id = batches.profile_id WHERE jobs.id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ApiError("not_found", "This job is no longer here.", status=404)
    return row


def _messages(connection: sqlite3.Connection, job_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT chat_messages.* FROM chat_messages JOIN chats ON chats.id = chat_id "
        "WHERE job_id = ? ORDER BY chat_messages.id",
        (job_id,),
    ).fetchall()


def _message(row: sqlite3.Row, contact: ContactDetails | None) -> ChatMessage:
    text = row["content"]
    if row["role"] == "assistant" and contact is not None:
        text = restore_placeholders(text, contact)
    return ChatMessage(
        id=row["id"],
        role=row["role"],
        text=text,
        had_image=row["had_image"],
        state=row["state"],
        created_at=row["created_at"],
    )


def _chat(connection: sqlite3.Connection, job_id: int, now: str) -> int:
    connection.execute(
        "INSERT INTO chats (job_id, created_at, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT (job_id) DO UPDATE SET updated_at = excluded.updated_at",
        (job_id, now, now),
    )
    row = connection.execute("SELECT id FROM chats WHERE job_id = ?", (job_id,)).fetchone()
    return int(row["id"])


def _add(
    connection: sqlite3.Connection,
    chat_id: int,
    role: Literal["user", "assistant"],
    text: str,
    state: MessageState,
    now: str,
    had_image: bool = False,
) -> None:
    connection.execute(
        "INSERT INTO chat_messages (chat_id, role, content, had_image, state, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (chat_id, role, text, had_image, state, now),
    )


def _question_to_repeat(
    connection: sqlite3.Connection, rows: list[sqlite3.Row], *, has_image: bool
) -> sqlite3.Row:
    question = next((row for row in reversed(rows) if row["role"] == "user"), None)
    if question is None:
        raise ApiError("not_found", "There is no question to answer again.", status=404)
    if question["had_image"] and not has_image:
        raise ApiError(
            "picture_gone",
            "Pictures are not saved. Please add the picture and ask again.",
            status=409,
        )
    connection.execute(
        "DELETE FROM chat_messages WHERE chat_id = ? AND id > ?",
        (question["chat_id"], question["id"]),
    )
    return question


def _facts(connection: sqlite3.Connection, job: sqlite3.Row) -> ChatFacts:
    labels = {status.id: status.label for status in read_statuses(connection)}
    approved = connection.execute(
        "SELECT data_json FROM profiles WHERE state = 'approved'"
    ).fetchone()
    resume = TailoredResume.model_validate_json(job["resume_json"])
    return ChatFacts(
        title=job["title"],
        company=job["company"],
        location=job["location"] or "",
        status=labels[job["status_id"]],
        fit=Fit.model_validate_json(job["fit_json"]),
        posting=job["description_text"],
        resume=resume,
        resume_profile=Profile.model_validate_json(job["profile_json"]),
        profile=Profile.model_validate_json(
            approved["data_json"] if approved else job["profile_json"]
        ),
        note=job["note"],
    )


def _decode(image: str) -> bytes:
    try:
        return base64.b64decode(image, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ApiError(
            "not_an_image", "This isn't a PNG, JPEG or WebP picture.", status=422
        ) from error

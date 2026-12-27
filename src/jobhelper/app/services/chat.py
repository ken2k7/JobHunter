"""The chats: one for each job, and one for several resumes (SPEC.md Section 18).

An answer can end with orders to change files. They are carried out in the background, so Dad can
close the window. The words themselves are never logged.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import sqlite3
import threading
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from jobhelper.app.chat.checks import Restorer, find_secrets, hide_contact_details
from jobhelper.app.chat.context import conversation
from jobhelper.app.chat.images import prepare_image
from jobhelper.app.chat.wishes import WishFinder
from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.app.services.changing import Changing, Outcome, Wish
from jobhelper.app.services.chat_facts import ChatFacts, remembered_words
from jobhelper.app.services.chat_log import (
    TOGETHER,
    ChatJob,
    ChatMessage,
    Details,
    MessageState,
    SavedChange,
    add_message,
    can_undo,
    chat_for,
    details_of,
    find_chat,
    messages,
    one_message,
    shown_message,
    update_change,
)
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.files import Files
from jobhelper.app.services.versions import DocumentKind
from jobhelper.shared.engines.base import (
    PAUSING_ERRORS,
    CancelToken,
    ChatEngine,
    ChatImage,
    ChatRequest,
    ChatTurn,
    EngineError,
    EngineErrorCode,
)
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import ContactDetails, utc_now, utc_text

LONGEST_QUESTION = 4_000
MOST_TOGETHER = 20
CONVERSATION_LETTERS = 60_000


class ChatInfo(BaseModel):
    job_id: int  # 0 is the chat for several resumes. It has no company and no title.
    company: str
    title: str
    posting_url: str
    has_letter: bool
    is_connected: bool
    is_answering: bool
    messages: list[ChatMessage]
    chosen: list[ChatJob]  # The resumes of the last question that are still here.


class NewMessage(BaseModel):
    model_config = {"extra": "forbid"}

    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=LONGEST_QUESTION)] = ""
    image: str | None = None  # The file as Base64.
    is_checked: bool = False  # Dad looked at the warning and wants to send it like this.
    again: bool = False  # Answer the last question once more, without a new one.
    jobs: Annotated[list[int], Field(max_length=MOST_TOGETHER)] = []  # Only for several resumes.


class ToUndo(BaseModel):
    """Without a job, everything that this answer changed."""

    model_config = {"extra": "forbid"}

    job_id: int | None = None
    kind: DocumentKind | None = None


class ChatPiece(BaseModel):
    """Part of an answer. The last piece is always "done" or "failed".

    "changing" says that the answer is saved and that files are being changed now.
    """

    kind: Literal["text", "changing", "done", "failed"]
    text: str = ""
    code: EngineErrorCode | None = None


@dataclass(frozen=True)
class _Work:
    """What a change needs to know, also when it is tried again later."""

    job_id: int  # Of the chat.
    chat_id: int
    said: list[str]
    conversation: str
    stop: CancelToken


@dataclass(frozen=True)
class Question:
    """Checked and saved. Only the answer is missing."""

    work: _Work
    jobs: list[ChatJob]  # Whose files the answer can change.
    request: ChatRequest
    engine: ChatEngine
    contact: ContactDetails | None


@dataclass(frozen=True)
class Again:
    """Changes that did not work, for one more try."""

    work: _Work
    message_id: int


class Chats:
    def __init__(
        self,
        db: Database,
        contacts: Contacts,
        files: Files,
        facts: ChatFacts,
        changing: Changing,
        engine: Callable[[], ChatEngine | None],
        is_connected: Callable[[], bool],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = db
        self._contacts = contacts
        self._files = files
        self._facts = facts
        self._changing = changing
        self._engine = engine
        self._is_connected = is_connected
        self._clock = clock
        self._lock = threading.Lock()
        self._answering: dict[int, CancelToken] = {}
        self._tasks: dict[CancelToken, asyncio.Task[None]] = {}  # Files that are changed now.

    # --- Reading --------------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Does not load the engine, because every screen asks this at the start."""
        return self._is_connected()

    def read(self, job_id: int) -> ChatInfo:
        contact, is_answering = self._contacts.read(), job_id in self._answering
        with self._db.reading() as connection:
            job = None if job_id == TOGETHER else _find(connection, job_id)
            rows = messages(connection, job_id)
            shown = [
                shown_message(connection, row, contact, is_working=is_answering) for row in rows
            ]
            asked = next((message for message in reversed(shown) if message.jobs), None)
            chosen = [job for job in asked.jobs if _is_here(connection, job)] if asked else []
        return ChatInfo(
            job_id=job_id,
            company=job["company"] if job else "",
            title=job["title"] if job else "",
            posting_url=job["posting_url"] if job else "",
            has_letter=bool(job and job["letter_json"]),
            is_connected=self.is_connected(),
            is_answering=is_answering,
            messages=shown,
            chosen=chosen,
        )

    def title(self, job_id: int) -> str:
        with self._db.reading() as connection:
            job = _find(connection, job_id)
        return f"Ask about: {job['title']} at {job['company']}"

    # --- Asking ---------------------------------------------------------------------------

    def ask(self, job_id: int, new: NewMessage) -> Question:
        """Every reason to refuse is found here, before the answer starts."""
        stop = self._begin(job_id)
        try:
            return self._prepare(job_id, new, stop)
        except BaseException:
            self._forget(job_id, stop)
            raise

    def _begin(self, job_id: int) -> CancelToken:
        stop = CancelToken()
        with self._lock:
            if job_id in self._answering:
                raise ApiError("busy", "Wait for the answer, or press Stop.", status=409)
            self._answering[job_id] = stop
        return stop

    def release(self, question: Question | Again) -> None:
        """Also needed when the window was closed before the answer started."""
        if question.work.stop not in self._tasks:
            self._forget(question.work.job_id, question.work.stop)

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
            rows = messages(connection, job_id)
            text, details = new.text, Details()
            if new.again:
                question = _question_to_repeat(connection, rows, has_image=image is not None)
                rows = [row for row in rows if row["id"] < question["id"]]
                text, details = question["content"], details_of(question)
            elif not text and image is None:
                raise ApiError("invalid_input", "Please type your question.", status=422)
            elif job_id == TOGETHER:
                details.jobs = _chosen(connection, new.jobs)
            if not (new.is_checked or new.again) and (found := find_secrets(text)):
                raise ApiError(
                    "looks_private",
                    "This looks private. Please check it before you send it.",
                    status=422,
                    fields=[FieldProblem(path="text", problem=kind) for kind in found],
                )
            jobs = details.jobs or [_as_job(_find(connection, job_id))]
            history = remembered_words(rows)
            request = self._request(connection, job_id, jobs, text, image, history, contact)
            now = utc_text(self._clock())
            chat_id = chat_for(connection, job_id, now)
            if not new.again:
                had_image = image is not None
                add_message(
                    connection, chat_id, "user", text, "complete", now,
                    had_image=had_image, details=details,
                )  # fmt: skip
        work = _work(job_id, chat_id, rows, text, contact, stop)
        return Question(work, jobs, request, engine, contact)

    def _request(
        self,
        connection: sqlite3.Connection,
        job_id: int,
        jobs: Sequence[ChatJob],
        text: str,
        image: ChatImage | None,
        history: Sequence[ChatTurn],
        contact: ContactDetails | None,
    ) -> ChatRequest:
        if job_id == TOGETHER:
            chosen = [job.job_id for job in jobs]
            return self._facts.for_several(connection, chosen, text, history, contact)
        return self._facts.for_job(connection, job_id, text, image, history, contact)

    # --- Answering ------------------------------------------------------------------------

    async def answer(self, question: Question) -> AsyncGenerator[ChatPiece]:
        """Whatever happens, the words that arrived are saved."""
        words: list[str] = []
        finder, restorer = WishFinder(), Restorer(question.contact)
        state: MessageState = "stopped"  # Also when the window is closed in the middle.
        code: EngineErrorCode | None = None
        task: asyncio.Task[None] | None = None
        try:
            stream = question.engine.stream(question.request, question.work.stop)
            async with aclosing(stream) as events:  # type: ignore[type-var]
                async for event in events:
                    if event.kind == "text" and (new := finder.add(event.text)):
                        words.append(new)
                        if text := restorer.add(new):
                            yield ChatPiece(kind="text", text=text)
            words.append(rest := finder.end())
            if text := restorer.add(rest) + restorer.end():
                yield ChatPiece(kind="text", text=text)
            state = "complete"
        except EngineError as error:
            if error.code != "cancelled":
                state, code = "failed", error.code
        except Exception as error:
            log_event("chat_failed", error=error)
            state, code = "failed", "unknown"
        finally:
            wishes = finder.wishes if state == "complete" else {}
            changes = _planned(question, wishes)
            number = self._save(question.work.chat_id, "".join(words).strip(), state, changes)
            if number is not None and changes:
                task = self._start(question.work, number)
            self.release(question)
            log_event("chat_answered", state=state, code=code, changes=len(changes))
        if task is not None:
            yield ChatPiece(kind="changing")
            await asyncio.wait([task])  # It goes on when Dad closes the window here.
        yield ChatPiece(kind="failed", code=code) if code else ChatPiece(kind="done")

    def _save(
        self, chat_id: int, text: str, state: MessageState, changes: list[SavedChange]
    ) -> int | None:
        now = utc_text(self._clock())
        with self._db.writing() as connection:
            # Dad can clear the chat while the answer still arrives.
            if not connection.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone():
                return None
            details = Details(changes=changes)
            return add_message(connection, chat_id, "assistant", text, state, now, details=details)

    # --- Changing files -------------------------------------------------------------------

    def _start(self, work: _Work, message_id: int) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(self._change_files(work, message_id))
        self._tasks[work.stop] = task
        return task

    async def _change_files(self, work: _Work, message_id: int) -> None:
        """One file after the other. When the AI can't go on, the rest waits for another try."""
        try:
            with self._db.reading() as connection:
                changes = details_of(one_message(connection, work.job_id, message_id)).changes
            for number, change in enumerate(changes):
                if change.state != "waiting":
                    continue
                self._remember(message_id, number, state="working")
                outcome = await self._changing.change(
                    change.job_id,
                    change.kind,
                    Wish(change.wish, work.said, work.conversation),
                    "together" if work.job_id == TOGETHER else "chat",
                    work.stop,
                )
                self._remember(message_id, number, **_fields(outcome))
                if outcome.problem in PAUSING_ERRORS or outcome.problem == "cancelled":
                    for later in range(number + 1, len(changes)):
                        if changes[later].state == "waiting":
                            self._remember(
                                message_id, later, state="failed", problem=outcome.problem
                            )
                    break
        except Exception as error:  # Dad can have deleted the chat or the job.
            log_event("chat_change_failed", error=error)
        finally:
            del self._tasks[work.stop]
            self._forget(work.job_id, work.stop)

    def _remember(self, message_id: int, number: int, **new: object) -> None:
        with self._db.writing() as connection:
            update_change(connection, message_id, number, **new)

    def prepare_again(self, job_id: int, message_id: int) -> Again:
        """Only the files that could not be changed. The answer itself stays."""
        stop = self._begin(job_id)
        try:
            with self._db.writing() as connection:
                row = one_message(connection, job_id, message_id)
                rows = [r for r in messages(connection, job_id) if r["id"] < message_id]
                for number, change in enumerate(details_of(row).changes):
                    if change.state not in ("done", "nothing"):
                        update_change(connection, message_id, number, state="waiting", problem=None)
            question = rows[-1]["content"] if rows else ""
            work = _work(job_id, row["chat_id"], rows[:-1], question, self._contacts.read(), stop)
        except BaseException:
            self._forget(job_id, stop)
            raise
        return Again(work, message_id)

    async def change_again(self, wanted: Again) -> AsyncGenerator[ChatPiece]:
        task = self._start(wanted.work, wanted.message_id)
        yield ChatPiece(kind="changing")
        await asyncio.wait([task])
        yield ChatPiece(kind="done")

    def undo(self, job_id: int, message_id: int, wanted: ToUndo) -> ChatInfo:
        """Takes back what an answer changed. The files that it made stay in the folder."""
        stop = self._begin(job_id)
        try:
            with self._db.reading() as connection:
                changes = details_of(one_message(connection, job_id, message_id)).changes
                found = [
                    (number, change)
                    for number, change in enumerate(changes)
                    if wanted.job_id in (None, change.job_id)
                    and wanted.kind in (None, change.kind)
                    and can_undo(connection, change)
                ]
            if not found:
                raise ApiError(
                    "changed",
                    "This was changed again since then. Ask in the chat for what you want.",
                    status=409,
                )
            for number, change in found:
                self._files.undo(change.job_id, change.kind, change.version or 0)
                self._remember(message_id, number, undone=True)
        finally:
            self._forget(job_id, stop)
        return self.read(job_id)

    # --- Stopping and deleting ------------------------------------------------------------

    def stop(self, job_id: int) -> None:
        if token := self._answering.get(job_id):
            token.cancel()

    def stop_all(self) -> None:
        for token in list(self._answering.values()):
            token.cancel()

    def clear(self, job_id: int) -> ChatInfo:
        self.stop(job_id)
        with self._db.writing() as connection:
            if job_id != TOGETHER:
                _find(connection, job_id)
            connection.execute("DELETE FROM chats WHERE id = ?", (find_chat(connection, job_id),))
        return self.read(job_id)


def _find(connection: sqlite3.Connection, job_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    if row is None:
        raise ApiError("not_found", "This job is no longer here.", status=404)
    return row


def _is_here(connection: sqlite3.Connection, job: ChatJob) -> bool:
    found = connection.execute("SELECT 1 FROM jobs WHERE id = ?", (job.job_id,)).fetchone()
    return found is not None


def _as_job(row: sqlite3.Row) -> ChatJob:
    return ChatJob(job_id=row["id"], title=row["title"], company=row["company"])


def _chosen(connection: sqlite3.Connection, jobs: Sequence[int]) -> list[ChatJob]:
    if not jobs:
        raise ApiError("no_jobs", "Choose the resumes first.", status=422)
    return [_as_job(_find(connection, job_id)) for job_id in dict.fromkeys(jobs)]


def _planned(question: Question, wishes: dict[DocumentKind, str]) -> list[SavedChange]:
    is_shared = question.work.job_id == TOGETHER
    return [
        SavedChange(**job.model_dump(), kind=kind, state="waiting", wish=wish)
        for job in question.jobs
        for kind, wish in wishes.items()
        if kind == "resume" or not is_shared
    ]


def _fields(outcome: Outcome) -> dict[str, object]:
    return {name: getattr(outcome, name) for name in Outcome.__dataclass_fields__}


def _work(
    job_id: int,
    chat_id: int,
    rows: Sequence[sqlite3.Row],
    text: str,
    contact: ContactDetails | None,
    stop: CancelToken,
) -> _Work:
    """What Dad has said so far. His contact details never leave the laptop."""
    asked = [row["content"] for row in rows if row["role"] == "user"]
    said = [hide_contact_details(words, contact) for words in (*asked, text) if words]
    turns = [
        turn.model_copy(update={"text": hide_contact_details(turn.text, contact)})
        for turn in remembered_words(rows)
    ]
    words = conversation(turns, hide_contact_details(text, contact), CONVERSATION_LETTERS)
    return _Work(job_id, chat_id, said, words, stop)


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


def _decode(image: str) -> bytes:
    try:
        return base64.b64decode(image, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ApiError(
            "not_an_image", "This isn't a PNG, JPEG or WebP picture.", status=422
        ) from error

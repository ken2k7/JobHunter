"""The saved messages of the chats, with what each answer changed (SPEC.md Section 18.4)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, Field

from jobhelper.app.documents.changes import ResumeChange
from jobhelper.app.errors import ApiError
from jobhelper.app.services.changing import ChangeProblem, ChangeState
from jobhelper.app.services.versions import DocumentKind, newest_version
from jobhelper.shared.models import ContactDetails
from jobhelper.shared.privacy import restore_placeholders

TOGETHER = 0  # The number of the chat for several resumes. Jobs start with 1.

MessageState = Literal["complete", "stopped", "failed"]


class ChatJob(BaseModel):
    job_id: int
    title: str
    company: str


class ChatChange(ChatJob):
    """What an answer did to one file."""

    kind: DocumentKind
    state: ChangeState
    version: int | None = None
    changes: list[ResumeChange] = []
    file_name: str = ""
    was_edited: bool = False  # Dad had changed the file before in Word himself.
    put_back: bool = False
    is_new: bool = False
    not_done: list[str] = []
    problem: ChangeProblem | None = None
    undone: bool = False
    can_undo: bool = False


class SavedChange(ChatChange):
    wish: str  # For another try, and so that the AI remembers it.


class Details(BaseModel):
    jobs: list[ChatJob] = Field(default_factory=list)  # What a question for several jobs is about.
    changes: list[SavedChange] = Field(default_factory=list)


class ChatMessage(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    text: str
    had_image: bool
    state: MessageState
    created_at: str
    jobs: list[ChatJob] = []
    changes: list[ChatChange] = []


def details_of(row: sqlite3.Row) -> Details:
    saved = row["details_json"]
    return Details.model_validate_json(saved) if saved else Details()


def key_of(job_id: int) -> int | None:
    return None if job_id == TOGETHER else job_id


def find_chat(connection: sqlite3.Connection, job_id: int) -> int | None:
    row = connection.execute("SELECT id FROM chats WHERE job_id IS ?", (key_of(job_id),)).fetchone()
    return int(row["id"]) if row else None


def chat_for(connection: sqlite3.Connection, job_id: int, now: str) -> int:
    known = find_chat(connection, job_id)
    if known is not None:
        connection.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, known))
        return known
    made = connection.execute(
        "INSERT INTO chats (job_id, created_at, updated_at) VALUES (?, ?, ?)",
        (key_of(job_id), now, now),
    )
    return int(made.lastrowid or 0)


def messages(connection: sqlite3.Connection, job_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM chat_messages WHERE chat_id = ? ORDER BY id",
        (find_chat(connection, job_id),),
    ).fetchall()


def one_message(connection: sqlite3.Connection, job_id: int, message_id: int) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM chat_messages WHERE id = ? AND chat_id = ?",
        (message_id, find_chat(connection, job_id)),
    ).fetchone()
    if row is None:
        raise ApiError("not_found", "This answer is no longer here.", status=404)
    return row


def add_message(
    connection: sqlite3.Connection,
    chat_id: int,
    role: Literal["user", "assistant"],
    text: str,
    state: MessageState,
    now: str,
    *,
    had_image: bool = False,
    details: Details | None = None,
) -> int:
    has_more = details is not None and (details.jobs or details.changes)
    made = connection.execute(
        "INSERT INTO chat_messages (chat_id, role, content, had_image, state, created_at, "
        "details_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            chat_id,
            role,
            text,
            had_image,
            state,
            now,
            details.model_dump_json() if details and has_more else None,
        ),
    )
    return int(made.lastrowid or 0)


def update_change(
    connection: sqlite3.Connection, message_id: int, number: int, **new: Any
) -> SavedChange | None:
    """``None`` when Dad has deleted the chat in the meantime."""
    row = connection.execute(
        "SELECT details_json FROM chat_messages WHERE id = ?", (message_id,)
    ).fetchone()
    if row is None:
        return None
    details = details_of(row)
    details.changes[number] = changed = details.changes[number].model_copy(update=new)
    connection.execute(
        "UPDATE chat_messages SET details_json = ? WHERE id = ?",
        (details.model_dump_json(), message_id),
    )
    return changed


def can_undo(connection: sqlite3.Connection, change: ChatChange) -> bool:
    """Only the newest change of a file. The first letter has nothing before it."""
    if change.state != "done" or change.undone or change.is_new or change.version is None:
        return False
    newest = newest_version(connection, change.job_id, change.kind)
    return newest is not None and newest.shows == change.version


def shown_message(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    contact: ContactDetails | None,
    *,
    is_working: bool,
) -> ChatMessage:
    text, details = row["content"], details_of(row)
    if row["role"] == "assistant" and contact is not None:
        text = restore_placeholders(text, contact)
    changes = []
    for saved in details.changes:
        given = json.loads(saved.model_dump_json(exclude={"wish"}))
        change = ChatChange.model_validate(given)
        if change.state in ("waiting", "working") and not is_working:
            # The laptop was switched off in the middle. The file is as it was before.
            change = change.model_copy(update={"state": "failed", "problem": "cancelled"})
        changes.append(change.model_copy(update={"can_undo": can_undo(connection, change)}))
    return ChatMessage(
        id=row["id"],
        role=row["role"],
        text=text,
        had_image=row["had_image"],
        state=row["state"],
        created_at=row["created_at"],
        jobs=details.jobs,
        changes=changes,
    )

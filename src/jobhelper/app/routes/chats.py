"""The chat of each job, and the one for several resumes (SPEC.md Section 18). It is job 0."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel

from jobhelper.app.services.chat import Again, ChatInfo, ChatPiece, NewMessage, Question, ToUndo
from jobhelper.app.services.spend import SpendInfo
from jobhelper.app.state import State

router = APIRouter()


class ChatWindow(BaseModel):
    job_id: int


class WindowAnswer(BaseModel):
    opened: bool  # ``False`` when only a browser is used. Then the interface opens a tab.


class OnTop(ChatWindow):
    on: bool


@router.post("/windows/chat")
def open_chat_window(wanted: ChatWindow, state: State) -> WindowAnswer:
    title = state.chats.title(wanted.job_id)
    if state.desktop is None or state.address is None:
        return WindowAnswer(opened=False)
    state.desktop.open_chat(wanted.job_id, title, state.address(f"/windows/chat/{wanted.job_id}"))
    return WindowAnswer(opened=True)


@router.post("/windows/chat/on-top")
def keep_chat_on_top(wanted: OnTop, state: State) -> WindowAnswer:
    if state.desktop is None:
        return WindowAnswer(opened=False)
    return WindowAnswer(opened=state.desktop.keep_on_top(wanted.job_id, wanted.on))


@router.get("/spend")
def read_spending(state: State) -> SpendInfo:
    return state.spending.info()


@router.get("/chats/{job_id}")
def read_chat(job_id: int, state: State) -> ChatInfo:
    return state.chats.read(job_id)


def _asked(job_id: int, message: NewMessage, state: State) -> Iterator[Question]:
    question = state.chats.ask(job_id, message)
    try:
        yield question
    finally:
        state.chats.release(question)


@router.post("/chats/{job_id}/messages", response_class=EventSourceResponse)
async def send_message(
    question: Annotated[Question, Depends(_asked)], state: State
) -> AsyncIterator[ChatPiece]:
    async with aclosing(state.chats.answer(question)) as pieces:
        async for piece in pieces:
            yield piece


@router.post("/chats/{job_id}/messages/{message_id}/undo")
def undo_change(job_id: int, message_id: int, wanted: ToUndo, state: State) -> ChatInfo:
    return state.chats.undo(job_id, message_id, wanted)


def _tried_again(job_id: int, message_id: int, state: State) -> Iterator[Again]:
    wanted = state.chats.prepare_again(job_id, message_id)
    try:
        yield wanted
    finally:
        state.chats.release(wanted)


@router.post("/chats/{job_id}/messages/{message_id}/again", response_class=EventSourceResponse)
async def change_again(
    wanted: Annotated[Again, Depends(_tried_again)], state: State
) -> AsyncIterator[ChatPiece]:
    """Only the files that could not be changed before."""
    async with aclosing(state.chats.change_again(wanted)) as pieces:
        async for piece in pieces:
            yield piece


@router.post("/chats/{job_id}/stop")
def stop_answer(job_id: int, state: State) -> WindowAnswer:
    state.chats.stop(job_id)
    return WindowAnswer(opened=True)


@router.delete("/chats/{job_id}")
def clear_chat(job_id: int, state: State) -> ChatInfo:
    return state.chats.clear(job_id)

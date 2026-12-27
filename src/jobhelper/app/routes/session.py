"""Start-up information and live events."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import datetime

from fastapi import APIRouter
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel

from jobhelper import __version__
from jobhelper.app.errors import ApiError
from jobhelper.app.events import AppEvent
from jobhelper.app.services.claude import ClaudeInfo
from jobhelper.app.services.connection import HelperState
from jobhelper.app.services.settings import SetupStep, TextSize
from jobhelper.app.services.updates import UpdateInfo
from jobhelper.app.state import Mode, State

router = APIRouter()


class Health(BaseModel):
    ok: bool = True


class SessionInfo(BaseModel):
    version: str
    mode: Mode
    sample_data: bool
    setup_step: SetupStep
    setup_complete: bool
    text_size: TextSize
    helper_name: str
    helper_state: HelperState
    helper_here: bool  # This laptop also does the searching, so there is no other one.
    claude: ClaudeInfo | None  # ``None`` when Dad needs no Claude account of his own.
    chat_ready: bool
    has_window: bool  # ``False`` in a normal browser, which has no window to keep on top.
    can_make_pdf: bool  # Microsoft Word is on this laptop.
    space_needed_mb: int  # 0 while there is enough room for new files.
    restored_from: datetime | None  # The time of the backup that is used since a repair.
    update: UpdateInfo | None  # ``None`` where this app cannot replace itself.


@router.get("/health")
def health() -> Health:
    return Health()


@router.get("/session")
def session(state: State) -> SessionInfo:
    settings = state.settings.read()
    return SessionInfo(
        version=__version__,
        mode=state.mode,
        sample_data=state.sample_data,
        setup_step=settings.setup_step,
        setup_complete=settings.setup_complete,
        text_size=settings.text_size,
        helper_name=settings.helper_name,
        helper_state=state.connection.state(),
        helper_here=state.own_exchange is not None,
        claude=state.claude.info() if state.claude else None,
        has_window=state.desktop is not None,
        chat_ready=state.chats.is_connected(),
        can_make_pdf=state.word.is_installed(),
        space_needed_mb=state.space_needed_mb(),
        restored_from=datetime.fromisoformat(settings.restored_from)
        if settings.restored_from
        else None,
        update=state.updates.info() if state.updates else None,
    )


@router.post("/look-around")
def look_around(state: State) -> Health:
    """Sample jobs open in a window of their own."""
    if state.sample_data:
        raise ApiError("already_sample", "These are already sample jobs.", status=409)
    state.open_tour()
    return Health()


@router.get("/events", response_class=EventSourceResponse)
async def events(state: State) -> AsyncIterator[AppEvent]:
    # Closing it here forgets the window at once when it goes away.
    async with aclosing(state.events.listen()) as stream:
        async for event in stream:
            yield event

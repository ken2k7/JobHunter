"""Settings and connection checks."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr

from jobhelper.app.errors import ApiError
from jobhelper.app.services.chat_key import ChatTest
from jobhelper.app.services.claude import ClaudeInfo
from jobhelper.app.services.connection import ConnectionInfo
from jobhelper.app.services.settings import SettingsChange, TextSize
from jobhelper.app.state import State

router = APIRouter(prefix="/settings")


class ChatSettings(BaseModel):
    model: str
    models: list[str]  # The ones with a known price.
    key_saved: bool


class SettingsInfo(BaseModel):
    text_size: TextSize
    helper_name: str
    files_folder: str
    connection: ConnectionInfo
    chat: ChatSettings


class NewKey(BaseModel):
    key: SecretStr = Field(max_length=400)


class ConnectionTest(BaseModel):
    exchange: ConnectionInfo | None = None
    chat: ChatTest | None = None  # ``None`` when no key is saved.


def _info(state: State) -> SettingsInfo:
    saved = state.settings.read()
    return SettingsInfo(
        text_size=saved.text_size,
        helper_name=saved.helper_name,
        files_folder=str(state.folders.files_root),
        connection=state.connection.info(),
        chat=ChatSettings(
            model=state.spending.model,
            models=state.spending.models,
            key_saved=not state.sample_data and state.chat_key.is_saved(),
        ),
    )


@router.get("")
def read_settings(state: State) -> SettingsInfo:
    return _info(state)


@router.put("")
def change_settings(change: SettingsChange, state: State) -> SettingsInfo:
    given = change.model_dump(exclude_unset=True)
    state.spending.check(given.get("chat_warning_qar"), given.get("chat_stop_qar"))
    if given.get("chat_model") not in (None, *state.spending.models):
        raise ApiError("invalid_input", "This model isn't available.", status=422)
    state.settings.write(**given)
    state.events.publish("settings")
    state.events.publish("session")
    state.events.publish("spend")
    return _info(state)


@router.post("/exchange-folder")
def choose_exchange_folder(state: State) -> SettingsInfo:
    """Opens the Windows folder dialog. The interface can never send a path itself."""
    if state.desktop is None:
        raise ApiError("no_window", "Open Job Helper in its own window first.", status=409)
    folder = state.desktop.choose_folder()
    if folder is not None:
        state.connection.choose(folder)
        state.events.publish("settings")
        state.events.publish("session")
    return _info(state)


def _key_changed(state: State) -> SettingsInfo:
    state.events.publish("settings")
    state.events.publish("session")
    return _info(state)


def _refuse_sample(state: State) -> None:
    if state.sample_data:
        raise ApiError("not_available", "Sample data needs no key.", status=409)


@router.post("/gemini-key")
def save_gemini_key(new: NewKey, state: State) -> SettingsInfo:
    """The key goes into the password store of Windows. No answer ever contains it."""
    _refuse_sample(state)
    state.chat_key.save(new.key)
    return _key_changed(state)


@router.delete("/gemini-key")
def delete_gemini_key(state: State) -> SettingsInfo:
    _refuse_sample(state)
    state.chat_key.delete()
    return _key_changed(state)


@router.post("/claude")
def connect_claude(state: State) -> ClaudeInfo:
    """Installs Claude Code if it is missing, and opens Anthropic's sign-in page."""
    if state.claude is None:
        raise ApiError("not_available", "Claude is not used on this laptop.", status=409)
    return state.claude.connect()


@router.post("/test-connections")
def check_connections(
    state: State, only: Literal["exchange", "chat"] | None = None
) -> ConnectionTest:
    has_chat = only != "exchange" and not state.sample_data
    return ConnectionTest(
        exchange=None if only == "chat" else state.connection.info(),
        chat=state.chat_key.test() if has_chat else None,
    )

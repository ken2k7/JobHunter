"""Settings and connection checks."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from jobhelper.app.errors import ApiError
from jobhelper.app.services.connection import ConnectionInfo
from jobhelper.app.services.settings import SettingsChange, TextSize
from jobhelper.app.state import State

router = APIRouter(prefix="/settings")


class ChatSettings(BaseModel):
    model: str
    models: list[str]  # The ones with a known price.


class SettingsInfo(BaseModel):
    text_size: TextSize
    helper_name: str
    files_folder: str
    connection: ConnectionInfo
    chat: ChatSettings


class ConnectionTest(BaseModel):
    exchange: ConnectionInfo


def _info(state: State) -> SettingsInfo:
    saved = state.settings.read()
    return SettingsInfo(
        text_size=saved.text_size,
        helper_name=saved.helper_name,
        files_folder=str(state.folders.files_root),
        connection=state.connection.info(),
        chat=ChatSettings(model=state.spending.model, models=state.spending.models),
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


@router.post("/test-connections")
def test_connections(state: State) -> ConnectionTest:
    return ConnectionTest(exchange=state.connection.info())

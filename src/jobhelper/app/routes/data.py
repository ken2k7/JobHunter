"""Backups, deleting data and the problem report (SPEC.md Sections 19.5 and 20)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from jobhelper.app.errors import ApiError
from jobhelper.app.services.cleanup import DataInfo, JobDeletion
from jobhelper.app.services.support import SupportReport, write_report
from jobhelper.app.state import State

router = APIRouter()


class FolderToOpen(BaseModel):
    what: Literal["files", "backups"]


class Confirmed(BaseModel):
    """Nothing is deleted by an empty request."""

    delete_everything: Literal[True]


class Done(BaseModel):
    ok: bool = True


@router.get("/data")
def read_data(state: State) -> DataInfo:
    return state.cleanup.info()


@router.post("/data/open")
def open_data_folder(wanted: FolderToOpen, state: State) -> Done:
    folder = state.folders.files_root if wanted.what == "files" else state.folders.backups
    folder.mkdir(parents=True, exist_ok=True)
    state.open_path(folder)
    return Done()


@router.delete("/chats")
def delete_all_chats(state: State) -> DataInfo:
    state.cleanup.delete_chats()
    return state.cleanup.info()


@router.get("/jobs/{job_id}/deletion")
def read_job_deletion(job_id: int, state: State) -> JobDeletion:
    return state.cleanup.job(job_id)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, state: State) -> Done:
    state.cleanup.delete_job(job_id)
    if state.desktop is not None:
        state.desktop.close_chat(job_id)
    return Done()


@router.post("/data/delete-all")
def delete_everything(_: Confirmed, state: State) -> Done:
    """The app closes first, because Windows does not delete files that are in use."""
    if state.close_app is None:
        raise ApiError("not_available", "This is not possible now.", status=409)
    if not state.sample_data:
        state.chat_key.delete()  # If this fails, nothing else is deleted.
    state.wipe = state.cleanup.wipe(
        own_exchange=state.own_exchange is not None, companion=state.companion
    )
    state.close_app()
    return Done()


@router.post("/support/report")
def make_report(state: State) -> SupportReport:
    return write_report(state)

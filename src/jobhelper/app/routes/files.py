"""The folders and files on Dad's laptop (SPEC.md Section 17.6)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from jobhelper.app.services.files import FileTree
from jobhelper.app.state import State

router = APIRouter(prefix="/files")


class FileToOpen(BaseModel):
    """The file comes from the database. The interface never sends a path."""

    what: Literal["file", "folder"]


@router.get("/tree")
def read_tree(state: State) -> FileTree:
    return state.files.tree()


@router.post("/{file_id}/open")
def open_file(file_id: int, item: FileToOpen, state: State) -> FileTree:
    state.files.open_file(file_id, in_folder=item.what == "folder")
    return state.files.tree()


@router.post("/{file_id}/create")
def create_file_again(file_id: int, state: State) -> FileTree:
    state.files.create_again(file_id)
    return state.files.tree()

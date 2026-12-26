"""The Excel tracker (SPEC.md Section 15)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from jobhelper.app.services.excel import ExcelInfo
from jobhelper.app.state import State

router = APIRouter(prefix="/excel")


class StatusAnswer(BaseModel):
    label: str
    add: bool


@router.get("")
def read_excel(state: State) -> ExcelInfo:
    return state.tracker.info()


@router.post("/open")
def open_excel(state: State) -> ExcelInfo:
    state.files.show(state.tracker.file())
    return state.tracker.info()


@router.post("/statuses")
def answer_new_status(answer: StatusAnswer, state: State) -> ExcelInfo:
    """A word that Dad typed as a status becomes a real one only when he says so."""
    return state.tracker.answer(answer.label, add=answer.add)

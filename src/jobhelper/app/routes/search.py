"""What Dad is looking for, and which companies to check."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from jobhelper.app.services.employers import EmployerChange, EmployersInfo, NewEmployer
from jobhelper.app.state import State
from jobhelper.shared.models import Preferences

router = APIRouter()


class PreferencesInfo(BaseModel):
    preferences: Preferences | None  # ``None`` until Dad has filled them in.


@router.get("/preferences")
def read_preferences(state: State) -> PreferencesInfo:
    return PreferencesInfo(preferences=state.preferences.read())


@router.put("/preferences")
def save_preferences(preferences: Preferences, state: State) -> PreferencesInfo:
    state.preferences.save(preferences)
    state.events.publish("preferences")
    return PreferencesInfo(preferences=state.preferences.read())


@router.get("/employers")
def read_employers(state: State) -> EmployersInfo:
    return state.employers.info()


@router.post("/employers")
def add_employer(employer: NewEmployer, state: State) -> EmployersInfo:
    return state.employers.add(employer)


@router.post("/employers/find")
def find_employers(state: State) -> EmployersInfo:
    return state.employers.find_more()


@router.patch("/employers/{employer_id}")
def change_employer(employer_id: str, change: EmployerChange, state: State) -> EmployersInfo:
    return state.employers.change(employer_id, change)


@router.delete("/employers/{employer_id}")
def remove_employer(employer_id: str, state: State) -> EmployersInfo:
    return state.employers.remove(employer_id)

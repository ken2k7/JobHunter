"""Searches for new jobs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from pydantic import StringConstraints

from jobhelper.app.services.batches import BatchDetails, BatchesInfo
from jobhelper.app.state import State
from jobhelper.shared.models import MOST_INSTRUCTIONS, Contract

router = APIRouter(prefix="/batches")


class NewSearch(Contract):
    """What Dad wants from this search only, in his own words."""

    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=MOST_INSTRUCTIONS)
    ] = ""


@router.get("")
def read_batches(state: State) -> BatchesInfo:
    return state.batches.info()


@router.post("")
def start_batch(state: State, search: NewSearch) -> BatchesInfo:
    state.batches.start(search.instructions)
    return state.batches.info()


@router.get("/{batch_id}")
def read_batch(batch_id: int, state: State) -> BatchDetails:
    return state.batches.details(batch_id)

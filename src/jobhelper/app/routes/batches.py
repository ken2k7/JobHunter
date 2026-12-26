"""Searches for new jobs."""

from __future__ import annotations

from fastapi import APIRouter

from jobhelper.app.services.batches import BatchDetails, BatchesInfo
from jobhelper.app.state import State

router = APIRouter(prefix="/batches")


@router.get("")
def read_batches(state: State) -> BatchesInfo:
    return state.batches.info()


@router.post("")
def start_batch(state: State) -> BatchesInfo:
    state.batches.start()
    return state.batches.info()


@router.get("/{batch_id}")
def read_batch(batch_id: int, state: State) -> BatchDetails:
    return state.batches.details(batch_id)

"""Work that the Helper's laptop does."""

from __future__ import annotations

from fastapi import APIRouter

from jobhelper.app.services.requests import RequestInfo
from jobhelper.app.state import State

router = APIRouter(prefix="/requests")


@router.post("/{request_id}/cancel")
def cancel_request(request_id: str, state: State) -> RequestInfo:
    return state.requests.cancel(request_id)


@router.post("/{request_id}/retry")
def retry_request(request_id: str, state: State) -> RequestInfo:
    return state.requests.retry(request_id)

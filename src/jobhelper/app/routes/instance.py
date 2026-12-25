"""A second start of the app, or a click on a ``jobhelper://`` link, ends here."""

from __future__ import annotations

from fastapi import APIRouter

from jobhelper.app.instance import OPEN_PATH, OpenRequest
from jobhelper.app.routes.session import Health
from jobhelper.app.state import State

router = APIRouter()


@router.post(OPEN_PATH.removeprefix("/api"), include_in_schema=False)
def open_from_outside(request: OpenRequest, state: State) -> Health:
    if request.job_id is not None:
        state.events.publish("open", f"/jobs/{request.job_id}")
    if state.desktop is not None:
        state.desktop.show()
    return Health()

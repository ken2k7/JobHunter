"""Saved jobs and their statuses."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from jobhelper.app.errors import ApiError
from jobhelper.app.services.jobs import JobChange, JobDetails, JobFilter, JobList, SavedJob
from jobhelper.app.services.statuses import NewStatus, Status, StatusChange
from jobhelper.app.services.versions import DocumentKind
from jobhelper.app.state import State

router = APIRouter()


class ToOpen(BaseModel):
    """Only the kind of thing. The address or file comes from the database."""

    what: Literal["posting", "resume", "cover_letter", "notes", "folder"]


class ToPrint(BaseModel):
    what: DocumentKind


class StatusList(BaseModel):
    statuses: list[Status]


@router.get("/jobs")
def read_jobs(wanted: Annotated[JobFilter, Query()], state: State) -> JobList:
    return state.jobs.search(wanted)


@router.get("/jobs/{job_id}")
def read_job(job_id: int, state: State) -> JobDetails:
    return state.jobs.get(job_id)


@router.patch("/jobs/{job_id}")
def change_job(job_id: int, change: JobChange, state: State) -> SavedJob:
    return state.jobs.change(job_id, change)


@router.post("/jobs/{job_id}/open")
def open_job_item(job_id: int, item: ToOpen, state: State) -> SavedJob:
    if item.what != "posting":
        state.files.open(job_id, item.what)
        if item.what == "resume":
            return state.jobs.opened(job_id, "opened_resume")
        return state.jobs.saved(job_id)
    if not state.open_link(state.jobs.get(job_id).posting_url):
        raise ApiError("not_opened", "Your browser could not be opened.", status=500)
    return state.jobs.opened(job_id, "opened_posting")


@router.post("/jobs/{job_id}/pdf")
def open_job_pdf(job_id: int, item: ToPrint, state: State) -> SavedJob:
    """Makes the PDF if there is none of this version of the file, and opens it."""
    state.files.open_pdf(job_id, item.what)
    if item.what == "resume":
        return state.jobs.opened(job_id, "opened_resume")
    return state.jobs.saved(job_id)


@router.post("/jobs/{job_id}/put-back")
def put_everything_back(job_id: int, state: State) -> SavedJob:
    """A new version of the resume with every line of Dad's own one."""
    state.files.put_everything_back(job_id)
    return state.jobs.saved(job_id)


@router.get("/statuses")
def read_statuses(state: State) -> StatusList:
    return StatusList(statuses=state.statuses.all())


@router.post("/statuses")
def add_status(status: NewStatus, state: State) -> StatusList:
    return StatusList(statuses=state.statuses.add(status))


@router.patch("/statuses/{status_id}")
def change_status(status_id: str, change: StatusChange, state: State) -> StatusList:
    return StatusList(statuses=state.statuses.change(status_id, change))

"""Resume, contact details and profile."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Body, Header, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, StringConstraints

from jobhelper.app.services.profile import ContactInfo, Preview, ProfileInfo
from jobhelper.app.services.requests import RequestInfo
from jobhelper.app.state import State
from jobhelper.shared.models import ContactDetails, Profile, Sha256

router = APIRouter()


class ExtractRequest(BaseModel):
    """The hash of the text that Dad read and agreed to send."""

    model_config = {"extra": "forbid"}

    confirmed_sha256: Sha256


@router.get("/profile")
def read_profile(state: State) -> ProfileInfo:
    return state.profiles.info()


@router.post("/profile/upload")
async def upload_resume(
    request: Request,
    state: State,
    x_file_name: Annotated[str, Header(), StringConstraints(min_length=1, max_length=2000)],
) -> ProfileInfo:
    """The body is the file itself. Its name is percent-encoded, because headers are ASCII."""
    data = await request.body()
    return await run_in_threadpool(state.profiles.upload, unquote(x_file_name), data)


@router.post("/profile/preview")
def preview_profile(state: State) -> Preview:
    return state.profiles.preview()


@router.post("/profile/extract")
def extract_profile(body: ExtractRequest, state: State) -> RequestInfo:
    return state.profiles.extract(body.confirmed_sha256)


@router.put("/profile/draft")
def save_draft(profile: Annotated[Profile, Body()], state: State) -> ProfileInfo:
    return state.profiles.save_draft(profile)


@router.delete("/profile/draft")
def discard_draft(state: State) -> ProfileInfo:
    return state.profiles.discard_draft()


@router.post("/profile/approve")
def approve_profile(state: State) -> ProfileInfo:
    return state.profiles.approve()


@router.get("/contact")
def read_contact(state: State) -> ContactInfo:
    return state.profiles.contact()


@router.put("/contact")
def save_contact(contact: ContactDetails, state: State) -> ContactInfo:
    state.contacts.save(contact)
    state.events.publish("contact")
    state.events.publish("profile")  # The text that would be sent changes too.
    return state.profiles.contact()

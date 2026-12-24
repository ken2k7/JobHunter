"""The two requests with a single step: draft a profile and find employers (Section 8.3)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping

from jobhelper.shared.answers import EmployerListAnswer, ProfileAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.models import (
    Employer,
    EmployerListPayload,
    EmployerListResult,
    ProfilePayload,
    ProfileResult,
    SourceLink,
)
from jobhelper.shared.privacy import PrivacyError, assert_safe_to_send
from jobhelper.worker.context import Context
from jobhelper.worker.runner import NothingFinishedError, Plan, Stage

MAX_EMPLOYERS = 100


def fold_name(name: str) -> str:
    return re.sub(r"\W+", " ", name.casefold()).strip()


def employer_id(name: str) -> str:
    """The same employer gets the same ID every time it is found."""
    return f"emp_{hashlib.sha256(fold_name(name).encode()).hexdigest()[:12]}"


def valid_url(url: str | None) -> str | None:
    """AI answers can contain broken links. Keep only real web addresses."""
    try:
        return SourceLink(title="link", url=url or "").url
    except ValueError:
        return None


async def _extract_profile(context: Context) -> None:
    payload = context.request.parsed_payload()
    assert isinstance(payload, ProfilePayload)  # noqa: S101 - checked by the request contract
    try:
        answer = await context.ask(
            "extract_profile", ProfileAnswer, resume_text=payload.resume_text
        )
    except EngineError as error:
        if error.code == "invalid_output":
            raise NothingFinishedError(
                "invalid_output", "I couldn't read this resume well enough. Please try again."
            ) from error
        raise
    try:
        assert_safe_to_send(answer.model_dump(mode="json"), None)
    except PrivacyError as error:
        # Placeholders were sent, so contact details here would be invented.
        raise NothingFinishedError(
            "contact_details_returned", "The draft profile was not safe to use. Please try again."
        ) from error
    result = ProfileResult(profile=answer.profile, questions_for_review=answer.questions_for_review)
    context.checkpoint.save("profile", ProfileResult, result)


async def _find_employers(context: Context) -> None:
    payload = context.request.parsed_payload()
    assert isinstance(payload, EmployerListPayload)  # noqa: S101 - checked by the request contract
    answer = await context.ask(
        "employer_list",
        EmployerListAnswer,
        allow_web=True,
        profile=payload.profile,
        preferences=payload.preferences,
        known_employers=payload.known_employers,
    )
    seen = {fold_name(name) for name in payload.known_employers}
    employers: list[Employer] = []
    for found in answer.employers:
        name = fold_name(found.name)
        if not name or name in seen:
            continue
        seen.add(name)
        employers.append(
            Employer(
                id=employer_id(found.name),
                name=found.name,
                website=valid_url(found.website),
                careers_url=valid_url(found.careers_url),
                country=found.country,
                why=found.why,
                source="ai",
            )
        )
    if not employers:
        raise NothingFinishedError("no_employers", "I couldn't find any new companies.")
    result = EmployerListResult(employers=employers[:MAX_EMPLOYERS])
    context.checkpoint.save("employers", EmployerListResult, result)


def _collect_profile(context: Context) -> Mapping[str, bytes]:
    result = context.checkpoint.load("profile", ProfileResult)
    return {"profile.json": result.model_dump_json(indent=1).encode()}


def _collect_employers(context: Context) -> Mapping[str, bytes]:
    result = context.checkpoint.load("employers", EmployerListResult)
    return {"employers.json": result.model_dump_json(indent=1).encode()}


PROFILE_PLAN = Plan(
    stages=[Stage("extract_profile", "Reading your resume", _extract_profile)],
    collect=_collect_profile,
)
EMPLOYER_PLAN = Plan(
    stages=[Stage("employer_list", "Finding companies to check", _find_employers)],
    collect=_collect_employers,
)

"""Shapes that AI answers must have. Every answer is validated before use (Section 19.3).

These models have no defaults: strict structured output lists every property as required.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from jobhelper.shared.models import (
    ChangeReason,
    Contract,
    Profile,
    SourceLink,
    TailoredResume,
    Text,
    WorkType,
)


class ProfileAnswer(Contract):
    profile: Profile
    questions_for_review: list[str]


class WantedPlace(Contract):
    country: Text
    cities: list[Text]


class InstructionsAnswer(Contract):
    """Dad's preferences as they count for one search."""

    target_roles: list[Text]
    locations: list[WantedPlace]
    work_types: list[WorkType]
    remote: Literal["any", "remote", "hybrid", "on_site"]
    avoid_companies: list[Text]
    avoid_keywords: list[Text]
    must_have: list[Text]
    posted_within_days: int


class PlannedSearch(Contract):
    title: Text
    alternative_titles: list[Text]
    city: str | None
    country: Text
    boards: list[Literal["linkedin", "indeed", "bayt", "other"]]


class SearchPlanAnswer(Contract):
    searches: list[PlannedSearch]


class FoundEmployer(Contract):
    name: Text
    website: str | None
    careers_url: str | None
    country: str | None
    why: Text


class EmployerListAnswer(Contract):
    employers: list[FoundEmployer]


class PossibleJob(Contract):
    url: Text
    company: str | None
    title: str | None
    location: str | None


class WebResearchAnswer(Contract):
    jobs: list[PossibleJob]


class RequirementCheck(Contract):
    requirement: Text
    result: Literal["met", "partly_met", "not_met", "not_stated"]
    mandatory: bool
    evidence_ids: list[Text]


class JobScore(Contract):
    candidate_id: Text
    essential_requirements: Annotated[int, Field(ge=0, le=40)]
    relevant_experience: Annotated[int, Field(ge=0, le=25)]
    location_and_authorization: Annotated[int, Field(ge=0, le=15)]
    seniority: Annotated[int, Field(ge=0, le=10)]
    preferences_and_salary: Annotated[int, Field(ge=0, le=10)]
    requirements: list[RequirementCheck]
    missing_required_qualification: bool
    reasons: list[Text]
    gaps: list[Text]
    check_first: list[Text]
    scam_signs: list[Text]
    asks_for_payment: bool
    against_instructions: bool


class ScoreAnswer(Contract):
    scores: list[JobScore]


class CompanyBriefAnswer(Contract):
    company: Text
    position: Text
    sources: list[SourceLink]


class TailorAnswer(Contract):
    resume: TailoredResume
    change_reasons: list[ChangeReason]


class SentenceCheck(Contract):
    sentence_id: Text
    result: Literal["supported", "unsupported"]
    explanation: str


class VerifyAnswer(Contract):
    checks: list[SentenceCheck]


class FixedLine(Contract):
    sentence_id: Text
    text: Text
    source_ids: Annotated[list[Text], Field(min_length=1)]


class FixLinesAnswer(Contract):
    lines: list[FixedLine]

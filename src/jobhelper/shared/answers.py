"""Shapes that AI answers must have. Every answer is validated before use (Section 19.3).

These models have no defaults: strict structured output lists every property as required.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from jobhelper.shared.models import (
    Contract,
    CoverLetter,
    Profile,
    SourceLink,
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


class MorePlanAnswer(Contract):
    searches: list[PlannedSearch]
    briefs: list[Text]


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


class NewWords(Contract):
    """New words for one line of the resume. Lines that are not named stay as they are."""

    line_id: Text
    text: Text
    source_ids: Annotated[list[Text], Field(min_length=1)]
    why: Text
    requirement: str | None


class NewOrder(Contract):
    """What comes first in one list. The rest keeps its order, and nothing is removed."""

    list_id: Text  # "summary", "skills", or the ID of a job or another section.
    first: list[Text]
    why: Text
    requirement: str | None


class TailorAnswer(Contract):
    """Single changes, never a whole resume. So nothing can get lost on the way."""

    lines: list[NewWords]
    order: list[NewOrder]


class AskedWords(NewWords):
    his_words: str  # An exact quote, when he gave a new fact or asked to make this shorter.


class AskedLine(Contract):
    """One more line. Its facts come from the profile or from Dad's own message."""

    place: Text
    text: Text
    source_ids: list[Text]
    why: Text
    his_words: str


class AskedRemoval(Contract):
    line_id: Text
    his_words: Text  # An exact quote of where he asks for it.


class ChangeResumeAnswer(Contract):
    lines: list[AskedWords]
    order: list[NewOrder]
    added: list[AskedLine]
    removed: list[AskedRemoval]
    not_done: str


class LetterAnswer(Contract):
    letter: CoverLetter


class ChangeLetterAnswer(Contract):
    letter: CoverLetter
    not_done: str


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

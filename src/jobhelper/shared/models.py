"""Data contracts shared by both programs (SPEC.md Sections 8 and 9)."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    model_validator,
)

PROTOCOL_VERSION = 1


class Contract(BaseModel):
    """Base for every contract. Unknown fields are an error."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- Shared field types -------------------------------------------------------------------


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def utc_text(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Times must include a time zone")
    return value.astimezone(UTC)


def _require_uuid4(value: str) -> str:
    parsed = UUID(value)
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError("Request IDs must be lowercase UUID4 values")
    return value


def _require_web_url(value: str) -> str:
    if not re.match(r"^https?://[^\s/]+", value, re.IGNORECASE):
        raise ValueError("Only http and https links are accepted")
    if re.search(r"[\s\x00-\x1f]", value):
        raise ValueError("Links cannot contain spaces or control characters")
    return value


def _none_if_blank(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


UtcTime = Annotated[
    datetime, AfterValidator(_require_utc), PlainSerializer(utc_text, return_type=str)
]
RequestId = Annotated[str, AfterValidator(_require_uuid4)]
WebUrl = Annotated[str, StringConstraints(max_length=4000), AfterValidator(_require_web_url)]
Text = Annotated[str, StringConstraints(min_length=1)]
OptionalText = Annotated[str | None, BeforeValidator(_none_if_blank)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
YearOrMonth = Annotated[str, StringConstraints(pattern=r"^(\d{4}(-(0[1-9]|1[0-2]))?|unknown)$")]


# --- 9.1 Contact details (Dad's laptop only) ----------------------------------------------


class ContactDetails(Contract):
    full_name: Text
    email: OptionalText = None
    phone: OptionalText = None
    city_country: OptionalText = None
    address: OptionalText = None
    linkedin_url: OptionalText = None
    other_links: list[str] = []


# --- 9.2 Profile --------------------------------------------------------------------------


class Fact(Contract):
    id: Text
    text: Text


class Experience(Contract):
    """``start: null`` means unknown. ``end: null`` means the present job."""

    id: Text
    employer: Text
    title: Text
    location: OptionalText
    start: YearOrMonth | None
    end: YearOrMonth | None
    bullets: list[Fact]


class Education(Contract):
    id: Text
    institution: Text
    qualification: Text
    start: YearOrMonth | None
    end: YearOrMonth | None


class Skill(Contract):
    id: Text
    name: Text
    aliases: list[Text]


class Certification(Contract):
    id: Text
    name: Text
    issuer: OptionalText
    year: YearOrMonth | None
    expires: YearOrMonth | None


class Language(Contract):
    id: Text
    name: Text
    level: OptionalText


class OtherSection(Contract):
    """A part of the resume that has no place of its own, such as projects or awards."""

    id: Text
    title: Text
    items: list[Fact]


class Profile(Contract):
    schema_version: Literal[1]
    headline: Text
    summary_facts: list[Fact]
    experience: list[Experience]
    education: list[Education]
    skills: list[Skill]
    certifications: list[Certification]
    languages: list[Language]
    other_sections: list[OtherSection] = []

    def iter_ids(self) -> Iterator[str]:
        for fact in self.summary_facts:
            yield fact.id
        for job in self.experience:
            yield job.id
            for bullet in job.bullets:
                yield bullet.id
        yield from (item.id for item in self.education)
        yield from (item.id for item in self.skills)
        yield from (item.id for item in self.certifications)
        yield from (item.id for item in self.languages)
        for section in self.other_sections:
            yield section.id
            yield from (item.id for item in section.items)

    @model_validator(mode="after")
    def _ids_are_unique(self) -> Self:
        repeated = [name for name, count in Counter(self.iter_ids()).items() if count > 1]
        if repeated:
            raise ValueError(f"These IDs are used more than once: {', '.join(sorted(repeated))}")
        return self


# --- 9.3 Preferences ----------------------------------------------------------------------

WorkType = Literal["full_time", "part_time", "contract", "temporary", "internship"]


class PreferredLocation(Contract):
    country: Text
    cities: list[Text] = []


class MinimumSalary(Contract):
    amount: Annotated[float, Field(ge=0)] | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] = "QAR"
    period: Literal["hour", "day", "week", "month", "year"] = "month"


class Preferences(Contract):
    target_roles: Annotated[list[Text], Field(min_length=1, max_length=20)]
    locations: Annotated[list[PreferredLocation], Field(min_length=1, max_length=20)]
    open_to_relocation: bool = False
    work_types: list[WorkType] = ["full_time"]
    remote: Literal["any", "remote", "hybrid", "on_site"] = "any"
    minimum_salary: MinimumSalary = MinimumSalary()
    work_authorization: str = ""
    avoid_companies: list[Text] = []
    avoid_keywords: list[Text] = []
    must_have: list[Text] = []
    posted_within_days: Annotated[int, Field(ge=1, le=365)] = 30
    batch_size: Literal[5, 10, 15] = 10


# --- 9.4 Employer -------------------------------------------------------------------------


class Employer(Contract):
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    name: Text
    website: WebUrl | None = None
    careers_url: WebUrl | None = None
    country: OptionalText = None
    why: OptionalText = None
    source: Literal["ai", "dad", "helper"]
    adapter: str | None = None
    adapter_config: dict[str, str] = {}
    enabled: bool = True
    last_checked_at: UtcTime | None = None
    last_result: str | None = None


# --- 9.5 Requests -------------------------------------------------------------------------

RequestType = Literal["profile", "employer_list", "batch"]


MOST_INSTRUCTIONS = 1000  # Letters that Dad can write about one search.


class KnownJob(Contract):
    fingerprint: Sha256
    canonical_url: WebUrl


class ProfilePayload(Contract):
    """Redacted resume text. It never contains contact details."""

    resume_text: Annotated[str, StringConstraints(min_length=1, max_length=200_000)]


class EmployerListPayload(Contract):
    profile: Profile
    preferences: Preferences
    known_employers: list[Text] = []


class BatchPayload(Contract):
    profile: Profile
    preferences: Preferences
    employers: list[Employer]
    known_jobs: list[KnownJob]
    instructions: Annotated[str, StringConstraints(max_length=MOST_INSTRUCTIONS)] = ""


RequestPayload = ProfilePayload | EmployerListPayload | BatchPayload
_PAYLOADS: dict[str, type[ProfilePayload] | type[EmployerListPayload] | type[BatchPayload]] = {
    "profile": ProfilePayload,
    "employer_list": EmployerListPayload,
    "batch": BatchPayload,
}


class RequestEnvelope(Contract):
    protocol_version: int
    request_id: RequestId
    type: RequestType
    created_at: UtcTime
    app_version: Text
    payload_sha256: Sha256
    payload: dict[str, Any]

    def parsed_payload(self) -> RequestPayload:
        return _PAYLOADS[self.type].model_validate(self.payload)

    @model_validator(mode="after")
    def _payload_matches_type(self) -> Self:
        self.parsed_payload()
        return self


class CancelRequest(Contract):
    request_id: RequestId
    created_at: UtcTime


class Acknowledgement(Contract):
    """``repackage`` asks the worker to build the ZIP again (Section 20)."""

    request_id: RequestId
    result: Literal["imported", "repackage"]
    at: UtcTime


# --- 8.4 to 8.6 Worker state --------------------------------------------------------------

RequestState = Literal[
    "queued", "accepted", "running", "ready", "partial", "imported", "failed", "cancelled"
]
FINISHED_STATES: frozenset[str] = frozenset({"ready", "partial", "failed", "cancelled"})


class ProtocolFile(Contract):
    protocol_version: int


class Heartbeat(Contract):
    worker_version: Text
    at: UtcTime
    state: Literal["idle", "running", "paused"]
    engine: Text
    engine_ready: bool
    current_request_id: RequestId | None = None


class ProgressCounts(Contract):
    found: Annotated[int, Field(ge=0)] = 0
    unique: Annotated[int, Field(ge=0)] = 0
    open: Annotated[int, Field(ge=0)] = 0
    selected: Annotated[int, Field(ge=0)] = 0


class StatusFile(Contract):
    request_id: RequestId
    state: Literal["accepted", "running", "ready", "partial", "failed", "cancelled"]
    stage: str | None = None
    stage_number: int | None = None
    stage_count: int | None = None
    message: str = ""
    counts: ProgressCounts = ProgressCounts()
    warnings: list[str] = []
    error_code: str | None = None
    updated_at: UtcTime


# --- 9.6 Candidate job --------------------------------------------------------------------


class Verification(Contract):
    state: Literal["confirmed_open", "unverified", "closed"]
    checked_at: UtcTime
    evidence: Text


class CandidateJob(Contract):
    candidate_id: Text
    source: Text
    source_url: WebUrl
    apply_url: WebUrl | None = None
    canonical_url: WebUrl
    company: str
    title: str
    location: str | None = None
    posted_on: date | None = None
    closes_on: date | None = None
    salary_text: str | None = None
    employment_type: str | None = None
    description_text: str = ""
    employer_job_id: str | None = None
    flags: list[str] = []
    verification: Verification | None = None


# --- 9.7 to 9.9 Final job -----------------------------------------------------------------

FitLabel = Literal["strong", "good", "stretch"]


def fit_label(score: int) -> FitLabel | None:
    """Section 11.7. ``None`` means the job is dropped."""
    if score >= 75:
        return "strong"
    if score >= 60:
        return "good"
    return "stretch" if score >= 45 else None


class Fit(Contract):
    score: Annotated[int, Field(ge=45, le=100)]
    label: FitLabel
    reasons: list[Text]
    gaps: list[Text]
    check_first: list[Text]

    @model_validator(mode="after")
    def _label_matches_score(self) -> Self:
        if self.label != fit_label(self.score):
            raise ValueError("The match label does not agree with the score")
        return self


class SourceLink(Contract):
    title: Text
    url: WebUrl


class JobNotes(Contract):
    company: Text
    position: Text
    sources: list[SourceLink]


class CitedText(Contract):
    text: Text
    source_ids: Annotated[list[Text], Field(min_length=1)]


class TailoredExperience(Contract):
    experience_id: Text
    bullets: list[CitedText]


class TailoredSection(Contract):
    section_id: Text
    lines: list[CitedText]


class TailoredResume(Contract):
    headline: CitedText
    summary: list[CitedText]
    experience: list[TailoredExperience]
    skill_ids: list[Text]
    education_ids: list[Text]
    certification_ids: list[Text]
    language_ids: list[Text]
    other_sections: list[TailoredSection] = []


class CoverLetter(Contract):
    """Only the words between the greeting and "Yours sincerely".

    A sentence cites facts of the profile, or ``JOB`` for what it says about the job itself.
    """

    greeting: Text
    paragraphs: Annotated[list[list[CitedText]], Field(min_length=1)]


class ChangeReason(Contract):
    section: Literal[
        "headline",
        "summary",
        "experience",
        "skills",
        "education",
        "certifications",
        "languages",
        "other",
    ]
    target_id: str | None
    reason: Text
    requirement: str | None


class FinalJob(Contract):
    job_key: Annotated[str, StringConstraints(pattern=r"^job_\d{2,3}$")]
    fingerprint: Sha256
    company: Text
    title: Text
    location: str | None
    posting_url: WebUrl
    apply_url: WebUrl | None
    canonical_url: WebUrl
    source: Text
    posted_on: date | None
    closes_on: date | None
    salary_text: str | None
    verification: Verification
    fit: Fit
    notes: JobNotes
    resume: TailoredResume
    change_reasons: list[ChangeReason]
    cover_letter: CoverLetter | None = None
    posting_file: Annotated[str, StringConstraints(pattern=r"^postings/job_\d{2,3}\.txt$")]

    @model_validator(mode="after")
    def _closed_jobs_are_never_returned(self) -> Self:
        if self.verification.state == "closed":
            raise ValueError("A closed job cannot be part of a result")
        return self


# --- 9.10 Results -------------------------------------------------------------------------


class ManifestFile(Contract):
    path: Text
    size: Annotated[int, Field(ge=0)]
    sha256: Sha256


class ResultManifest(Contract):
    protocol_version: int
    request_id: RequestId
    type: RequestType
    state: Literal["ready", "partial"]
    created_at: UtcTime
    worker_version: Text
    engine: Text
    files: list[ManifestFile]


class EmployerCheck(Contract):
    employer_id: Text
    checked_at: UtcTime
    result: Literal["ok", "no_jobs", "needs_manual_check", "failed", "skipped"]
    jobs_found: Annotated[int, Field(ge=0)] = 0
    adapter: str | None = None
    adapter_config: dict[str, str] = {}
    detail: str = ""


class SourceFailure(Contract):
    source: Text
    reason: Text


class BatchCounts(Contract):
    found: Annotated[int, Field(ge=0)] = 0
    unique: Annotated[int, Field(ge=0)] = 0
    open: Annotated[int, Field(ge=0)] = 0
    selected: Annotated[int, Field(ge=0)] = 0
    removed: dict[str, int] = {}


class BatchResult(Contract):
    """``batch.json`` inside a result ZIP. Each job is in its own ``jobs/*.json`` file."""

    summary: Text
    counts: BatchCounts
    searches: list[str]
    failed_sources: list[SourceFailure]
    employer_checks: list[EmployerCheck]
    warnings: list[str]
    job_files: list[Annotated[str, StringConstraints(pattern=r"^jobs/job_\d{2,3}\.json$")]]


class ProfileResult(Contract):
    """``profile.json`` inside a result ZIP: a draft for a person to review."""

    profile: Profile
    questions_for_review: list[str]


class EmployerListResult(Contract):
    """``employers.json`` inside a result ZIP."""

    employers: list[Employer]

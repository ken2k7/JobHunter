"""The common interface for career systems (SPEC.md Section 11.3)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from pydantic import ValidationError
from rapidfuzz import fuzz

from jobhelper.shared.models import CandidateJob, PreferredLocation
from jobhelper.worker.pipeline.locations import match_location
from jobhelper.worker.pipeline.text import fold

JOBS_PER_EMPLOYER = 30
LISTED = "listed_by_employer"
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


class AdapterError(ValueError):
    """The saved settings or the answer of a career system cannot be used."""


@dataclass(frozen=True)
class AdapterMatch:
    adapter: str
    config: dict[str, str]


@dataclass(frozen=True)
class JobQuery:
    company: str
    titles: tuple[str, ...]
    locations: Sequence[PreferredLocation]
    open_to_relocation: bool = False
    limit: int = JOBS_PER_EMPLOYER


class CareerSiteAdapter(Protocol):
    name: str

    def detect(self, url: str, html: str) -> AdapterMatch | None: ...
    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]: ...


def token(config: dict[str, str], name: str) -> str:
    """Settings become part of a web address, so accept only simple names."""
    value = config.get(name, "")
    if not _TOKEN.match(value) or ".." in value:
        raise AdapterError(f"The {name} setting is not valid")
    return value


def find_first(pattern: str, *places: str) -> str | None:
    """The first group of the first match, unless it is not a simple name."""
    for place in places:
        for match in re.finditer(pattern, place, re.IGNORECASE):
            if _TOKEN.match(match[1]):
                return match[1]
    return None


@dataclass
class FoundJob:
    """One job from a feed, before it is checked."""

    title: str
    url: str
    apply_url: str | None = None
    location: str | None = None
    job_id: str | None = None
    posted_on: date | None = None
    closes_on: date | None = None
    employment_type: str | None = None
    salary_text: str | None = None
    description: str = ""
    company: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


def title_score(title: str, wanted: Iterable[str]) -> float:
    folded = fold(title)
    return max((fuzz.token_set_ratio(folded, fold(w)) for w in wanted), default=0.0)


def choose(jobs: Iterable[FoundJob], query: JobQuery) -> list[FoundJob]:
    """Leave out other countries, then keep the titles closest to the search."""
    possible = [
        job
        for job in jobs
        if match_location(job.location, query.locations, relocation=query.open_to_relocation)
        != "mismatch"
    ]
    possible.sort(key=lambda job: -title_score(job.title, query.titles))
    return possible[: query.limit]


def to_candidates(
    jobs: Iterable[FoundJob], query: JobQuery, *, listed: bool = True
) -> list[CandidateJob]:
    """``listed`` means that the employer's own job feed shows these jobs as open now."""
    found = []
    for job in jobs:
        digest = hashlib.sha256(job.url.encode()).hexdigest()[:12]
        try:
            found.append(
                CandidateJob(
                    candidate_id=f"company_site-{digest}",
                    source="company_site",
                    source_url=job.url,
                    apply_url=job.apply_url,
                    canonical_url=job.url,
                    company=job.company or query.company,
                    title=job.title,
                    location=job.location,
                    posted_on=job.posted_on,
                    closes_on=job.closes_on,
                    salary_text=job.salary_text,
                    employment_type=job.employment_type,
                    description_text=job.description,
                    employer_job_id=job.job_id,
                    flags=[LISTED] if listed else [],
                )
            )
        except ValidationError:
            continue  # A job without a real web address cannot be shown to Dad.
    return found

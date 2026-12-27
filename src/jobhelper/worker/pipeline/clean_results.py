"""Stage 5: merge repeats, remove clear mismatches and keep the best 100 (Section 11.5)."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, timedelta

from pydantic import Field
from rapidfuzz import fuzz

from jobhelper.shared.answers import PlannedSearch
from jobhelper.shared.models import (
    BatchPayload,
    CandidateJob,
    Contract,
    Preferences,
    PreferredLocation,
)
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.check_employers import EmployerResults
from jobhelper.worker.pipeline.locations import countries_in, match_location
from jobhelper.worker.pipeline.plan_searches import batch_payload, planned_titles
from jobhelper.worker.pipeline.search_boards import ON_BOARD, SourceResults
from jobhelper.worker.pipeline.text import clean_text, contains_words, fold, fold_country
from jobhelper.worker.pipeline.urls import clean_url, is_job_board, url_key
from jobhelper.worker.sources.ats.base import LISTED, title_score

KEEP = 100
SAME_TITLE = 92
_COMPANY_ENDINGS = re.compile(
    r"(?: (?:llc|l l c|wll|w l l|ltd|limited|inc|incorporated|co|corp|corporation|company|plc|"
    r"gmbh|qpsc|q p s c|qsc|pjsc|fze|fzco|fz llc|est|pvt|private))+$"
)
_TITLE_NOISE = re.compile(r"\b(?:urgent|urgently|hiring|required|wanted|needed|m f d|f m d|m f)\b")


class CleanJob(Contract):
    job: CandidateJob
    fingerprint: str
    other_urls: list[str] = Field(default_factory=list)
    posting_url: str | None = None  # The page that stage 6 could open.


class CleanResults(Contract):
    jobs: list[CleanJob]
    removed: dict[str, int]


def normal_company(name: str) -> str:
    folded = fold(name)
    return _COMPANY_ENDINGS.sub("", folded) or folded


def city_of(location: str | None, wanted: Sequence[PreferredLocation]) -> str:
    """The city in a location text, or "" when it is not clear."""
    if not location:
        return ""
    for place in wanted:
        for city in place.cities:
            if contains_words(location, city):
                return fold(city)
    first = re.split(r"[,/|(]", location)[0]
    is_country = bool(countries_in(first)) or fold(first) in {"remote", "hybrid"}
    return "" if is_country else fold(first)


def normal_title(title: str, location: str | None) -> str:
    """The title without its place, so "Supervisor - Doha" equals "Supervisor"."""
    words = f" {_TITLE_NOISE.sub(' ', fold(title))} "
    for part in re.split(r"[,/|()]", location or ""):
        place = fold(part)
        if place:
            words = words.replace(f" {place} ", " ")
    return " ".join(words.split()) or fold(title)


def fingerprint(job: CandidateJob, wanted: Sequence[PreferredLocation]) -> str:
    parts = [
        normal_company(job.company),
        normal_title(job.title, job.location),
        city_of(job.location, wanted),
        fold(job.employer_job_id),
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _levels(title: str) -> set[str]:
    """Numbers and grades that make two similar titles different jobs."""
    return set(re.findall(r"\b(?:\d+|i{1,3}|iv|v)\b", title))


def likely_same(a: CandidateJob, b: CandidateJob, wanted: Sequence[PreferredLocation]) -> bool:
    if not normal_company(a.company) or normal_company(a.company) != normal_company(b.company):
        return False
    same_site = _site(a.canonical_url) == _site(b.canonical_url)
    ids = {fold(a.employer_job_id), fold(b.employer_job_id)}
    if same_site and len(ids) == 2 and "" not in ids:
        return False  # The employer itself says that these are two jobs.
    cities = {city_of(a.location, wanted), city_of(b.location, wanted)} - {""}
    if len(cities) > 1:
        return False
    first, second = normal_title(a.title, a.location), normal_title(b.title, b.location)
    if _levels(first) != _levels(second):
        return False
    return fuzz.token_sort_ratio(first, second) >= SAME_TITLE


def _site(url: str) -> str:
    return url_key(url).split("/")[0].split("?")[0]


def _source_rank(job: CandidateJob) -> int:
    """Lower is better. The employer's own page comes first."""
    if job.source == "company_site":
        return 0
    if is_job_board(job.canonical_url):
        return 2
    name = normal_company(job.company).split()
    host = re.sub(r"[^a-z0-9]", "", _site(job.canonical_url))
    own_page = bool(name) and ("".join(name) in host or (len(name[0]) >= 5 and name[0] in host))
    return 1 if own_page else 3


def listings(flags: Iterable[str]) -> list[str]:
    """Who listed the job. These flags are facts, so they stay. The others are made again."""
    return sorted({flag for flag in flags if flag == LISTED or flag.startswith(ON_BOARD)})


def merge(jobs: Sequence[CandidateJob]) -> tuple[CandidateJob, list[str]]:
    """The best record, with its gaps filled from the others."""
    ranked = sorted(
        jobs, key=lambda j: (_source_rank(j), -len(j.description_text), j.canonical_url)
    )
    best = ranked[0].model_copy(deep=True)
    for other in ranked[1:]:
        for name in ("location", "posted_on", "closes_on", "salary_text", "employment_type"):
            if getattr(best, name) is None:
                setattr(best, name, getattr(other, name))
        best.company = best.company or other.company
        best.title = best.title or other.title
        best.description_text = best.description_text or other.description_text
        best.employer_job_id = best.employer_job_id or other.employer_job_id
        if best.apply_url is None and other.apply_url and not is_job_board(other.apply_url):
            best.apply_url = other.apply_url
    best.flags = listings(flag for job in jobs for flag in job.flags)
    addresses = dict.fromkeys(job.canonical_url for job in ranked)
    return best, [url for url in addresses if url != best.canonical_url]


def group_repeats(
    jobs: Iterable[CandidateJob], wanted: Sequence[PreferredLocation]
) -> list[list[CandidateJob]]:
    groups: list[list[CandidateJob]] = []
    by_key: dict[str, list[CandidateJob]] = {}
    for job in sorted(jobs, key=lambda j: (_source_rank(j), j.canonical_url)):
        # Without a company and a title, a fingerprint would match unrelated jobs.
        keys = [url_key(job.canonical_url)]
        if job.company and job.title:
            keys.append(fingerprint(job, wanted))
        group = next((by_key[key] for key in keys if key in by_key), None)
        if group is None and job.title:
            group = next((g for g in groups if likely_same(g[0], job, wanted)), None)
        if group is None:
            group = []
            groups.append(group)
        group.append(job)
        for key in keys:
            by_key.setdefault(key, group)
    return groups


def tidy(job: CandidateJob) -> CandidateJob:
    """Step 1 and 2: plain text and an address without tracking."""
    return job.model_copy(
        update={
            "canonical_url": clean_url(job.canonical_url),
            "company": clean_text(job.company, 200).replace("\n", " "),
            "title": clean_text(job.title, 200).replace("\n", " "),
            "location": clean_text(job.location, 200).replace("\n", " ") or None,
            "description_text": clean_text(job.description_text),
        }
    )


def work_types(employment_type: str | None) -> set[str]:
    return {part.strip() for part in (employment_type or "").split(",") if part.strip()}


def mismatch(job: CandidateJob, preferences: Preferences, today: date) -> str | None:
    """Why a job clearly does not fit. ``None`` keeps it: unknown is not a mismatch."""
    company = normal_company(job.company)
    if any(company and company == normal_company(name) for name in preferences.avoid_companies):
        return "avoided"
    text = f"{job.title}\n{job.description_text}"
    if any(contains_words(text, word) for word in preferences.avoid_keywords):
        return "avoided"
    relocation = preferences.open_to_relocation
    if match_location(job.location, preferences.locations, relocation=relocation) == "mismatch":
        return "location"
    if job.posted_on and today - job.posted_on > timedelta(days=preferences.posted_within_days):
        return "too_old"
    kinds = work_types(job.employment_type)
    if kinds and preferences.work_types and not kinds & set(preferences.work_types):
        return "work_type"
    return None


def unknowns(job: CandidateJob, preferences: Preferences) -> list[str]:
    """Flags for missing facts, which the scoring step treats as "not stated"."""
    place = match_location(
        job.location, preferences.locations, relocation=preferences.open_to_relocation
    )
    missing = [
        flag
        for flag, applies in (
            ("location_unknown", place == "unknown"),
            ("other_city", place == "other_city"),
            ("posted_unknown", job.posted_on is None),
            ("work_type_unknown", not work_types(job.employment_type)),
        )
        if applies
    ]
    return [*listings(job.flags), *missing]


def clean(
    found: Iterable[CandidateJob], payload: BatchPayload, searches: list[PlannedSearch], today: date
) -> CleanResults:
    preferences = payload.preferences
    wanted = preferences.locations
    known_urls = {url_key(job.canonical_url) for job in payload.known_jobs}
    known_prints = {job.fingerprint for job in payload.known_jobs}
    removed: Counter[str] = Counter()
    kept: list[CleanJob] = []
    for group in group_repeats(map(tidy, found), wanted):
        removed["duplicate"] += len(group) - 1
        prints = {fingerprint(job, wanted) for job in group}
        best, others = merge(group)
        prints.add(fingerprint(best, wanted))
        if prints & known_prints or known_urls & {url_key(job.canonical_url) for job in group}:
            removed["known"] += 1
        elif reason := mismatch(best, preferences, today):
            removed[reason] += 1
        else:
            best.flags = unknowns(best, preferences)
            kept.append(
                CleanJob(job=best, fingerprint=fingerprint(best, wanted), other_urls=others)
            )
    titles = list(dict.fromkeys([*preferences.target_roles, *planned_titles(searches)]))
    skills = [skill.name for skill in payload.profile.skills]
    home = {fold_country(place.country) for place in wanted}

    def rank(item: CleanJob) -> tuple[float, str]:
        text = f"{item.job.title}\n{item.job.description_text}"
        matching = sum(contains_words(text, skill) for skill in skills)
        nearby = bool(countries_in(item.job.location) & home)
        points = title_score(item.job.title, titles) + 3 * min(matching, 10) + 5 * nearby
        return -points, item.job.canonical_url

    kept.sort(key=rank)
    if len(kept) > KEEP:
        removed["over_limit"] = len(kept) - KEEP
    counts = {reason: number for reason, number in sorted(removed.items()) if number}
    return CleanResults(jobs=kept[:KEEP], removed=counts)


async def clean_results(context: Context) -> None:
    checkpoint = context.checkpoint
    found = [
        *checkpoint.load("check_employers", EmployerResults).jobs,
        *checkpoint.load("search_boards", SourceResults).jobs,
        *checkpoint.load("web_research", SourceResults).jobs,
    ]
    searches = checkpoint.load("plan_searches", list[PlannedSearch])
    results = clean(found, batch_payload(context), searches, context.clock().date())
    checkpoint.save("clean_results", CleanResults, results)
    context.count(found=len(found), unique=len(results.jobs))

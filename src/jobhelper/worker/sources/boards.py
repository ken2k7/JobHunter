"""Job boards through JobSpy (SPEC.md Section 11.2).

No proxies, no sign-in and no way around blocks. A blocked board is reported and left alone.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.pipeline.text import clean_text, fold_country

RESULTS_PER_SEARCH = 25
FEWEST_RESULTS = 10
RESULTS_PER_BATCH = 150

_GULF = {"qatar", "saudi arabia", "united arab emirates", "kuwait", "bahrain", "oman"}
# ``None`` means that the board works in every country.
BOARD_COUNTRIES: dict[str, set[str] | None] = {
    "linkedin": None,
    "indeed": None,
    "bayt": _GULF | {"egypt", "jordan", "lebanon"},
    "naukri": {"india"},
    "seek": {"australia", "new zealand"},
    "hellowork": {"france"},
    "bdjobs": {"bangladesh"},
    "zip_recruiter": {"united states", "canada"},
}
# These boards leave the text of a job out of their lists, and it is needed to compare the job.
# LinkedIn has a setting of its own. Bayt allows visits to the pages of single jobs.
TEXT_ON_JOB_PAGE = frozenset({"linkedin", "bayt"})
_BLOCKED = re.compile(r"\b(?:403|429)\b|blocked|captcha|too many requests|forbidden", re.I)
_JOB_TYPES = {
    "fulltime": "full_time",
    "parttime": "part_time",
    "contract": "contract",
    "temporary": "temporary",
    "internship": "internship",
}
_PERIODS = {
    "yearly": "a year",
    "monthly": "a month",
    "weekly": "a week",
    "daily": "a day",
    "hourly": "an hour",
}


@dataclass(frozen=True)
class BoardQuery:
    title: str
    city: str | None
    country: str
    posted_within_days: int
    remote_only: bool = False
    read_descriptions: bool = False  # One more request for each job.
    results: int = RESULTS_PER_SEARCH

    @property
    def location(self) -> str:
        return f"{self.city}, {self.country}" if self.city else self.country


@dataclass
class BoardPage:
    """``empty`` means the board answered and had nothing. ``blocked`` means it refused."""

    state: Literal["ok", "empty", "blocked", "failed"]
    jobs: list[CandidateJob] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def refused_texts(self) -> bool:
        """The board answered the search, but not one question for the text of a job."""
        refused = any(_BLOCKED.search(warning) for warning in self.warnings)
        return refused and not any(job.description_text for job in self.jobs)


class BoardSearcher(Protocol):
    async def search(self, board: str, query: BoardQuery) -> BoardPage: ...


def boards_for_country(country: str, enabled: Mapping[str, bool]) -> list[str]:
    name = fold_country(country)
    return [
        board
        for board, countries in BOARD_COUNTRIES.items()
        if enabled.get(board, False) and (countries is None or name in countries)
    ]


def _value(row: Mapping[str, Any], name: str) -> Any:
    """Pandas marks missing values in several ways. Turn all of them into ``None``."""
    value = row.get(name)
    if value is None or value != value or str(value) in {"NaT", "<NA>", "nan", "None", ""}:
        return None
    return value


def _money(value: Any) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


def _salary(row: Mapping[str, Any]) -> str | None:
    low, high = _value(row, "min_amount"), _value(row, "max_amount")
    amounts = [_money(v) for v in dict.fromkeys(a for a in (low, high) if a is not None)]
    if not amounts or any(math.isinf(float(v)) for v in (low, high) if v is not None):
        return None
    period = _PERIODS.get(str(_value(row, "interval")), "")
    currency = _value(row, "currency") or ""
    return " ".join(f"{currency} {' to '.join(amounts)} {period}".split())


def _posted(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def row_to_candidate(board: str, row: Mapping[str, Any]) -> CandidateJob | None:
    """``None`` when a row has no usable link or title."""
    types = [_JOB_TYPES.get(t.strip()) for t in str(_value(row, "job_type") or "").split(",")]
    link = str(_value(row, "job_url") or "")
    direct = str(_value(row, "job_url_direct") or "")
    apply_url = direct if direct.startswith(("http://", "https://")) else None
    try:
        return CandidateJob(
            candidate_id=f"{board}-{hashlib.sha256(link.encode()).hexdigest()[:12]}",
            source=board,
            source_url=link,
            apply_url=apply_url,
            canonical_url=apply_url or link,
            company=str(_value(row, "company") or ""),
            title=str(row["title"]),
            location=_value(row, "location"),
            posted_on=_posted(_value(row, "date_posted")),
            salary_text=_salary(row),
            employment_type=", ".join(t for t in types if t) or None,
            description_text=clean_text(_value(row, "description")),
        )
    except (ValueError, KeyError):
        return None


class JobSpyBoards:
    """The real boards. JobSpy blocks while it works, so it runs in its own thread."""

    async def search(self, board: str, query: BoardQuery) -> BoardPage:
        return await asyncio.to_thread(self._search, board, query)

    def _search(self, board: str, query: BoardQuery) -> BoardPage:
        import jobspy
        from jobspy.model import Country

        # Indeed searches the USA unless it is told otherwise.
        name = fold_country(query.country)
        name = {"united kingdom": "uk", "united states": "usa"}.get(name, name)
        options: dict[str, Any] = {}
        try:
            options["country_indeed"] = Country(name)
        except ValueError:
            if board == "indeed":
                return BoardPage("failed", warnings=[f"Indeed does not cover {query.country}"])
        try:
            frame = jobspy.scrape_jobs(
                site_name=[board],
                search_term=query.title,
                location=query.location,
                results_wanted=query.results,
                hours_old=query.posted_within_days * 24,
                is_remote=query.remote_only,
                description_format="plain",
                fetch_description=query.read_descriptions,
                verbose=0,
                **options,
            )
        except Exception as error:
            # JobSpy reads pages that change without notice, so any error can come out of it.
            return BoardPage("blocked" if _BLOCKED.search(str(error)) else "failed")
        return page_from_frame(board, frame)


def page_from_frame(board: str, frame: Any) -> BoardPage:
    rows = frame.to_dict("records")
    jobs = [job for row in rows if (job := row_to_candidate(board, row)) is not None]
    error = frame.attrs.get("errors", {}).get(board)
    warnings = [str(w) for w in frame.attrs.get("warnings", {}).get(board, [])]
    if error:
        # Keep the rows that arrived before the board stopped answering.
        state: Literal["blocked", "failed"] = "blocked" if _BLOCKED.search(str(error)) else "failed"
        return BoardPage(state, jobs, warnings)
    return BoardPage("ok" if jobs else "empty", jobs, warnings)

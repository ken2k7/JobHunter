"""Decides from one page whether a job is open, closed or unclear (SPEC.md Section 11.6)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.pipeline.clean_results import normal_company, normal_title
from jobhelper.worker.pipeline.text import contains_words, fold
from jobhelper.worker.pipeline.urls import url_key
from jobhelper.worker.sources.generic_page import PostingDetails
from jobhelper.worker.sources.web import Page

SAME_NAME = 85
_GENERAL_PAGES = {
    *("", "careers", "career", "jobs", "job", "vacancies", "openings", "opportunities", "search"),
    *("positions", "home", "index", "join us", "work with us", "current openings", "all jobs"),
    *("job search", "search jobs", "en", "ar", "not found", "404", "expired"),
}


@dataclass(frozen=True)
class Verdict:
    state: Literal["confirmed_open", "unverified", "closed"]
    evidence: str
    is_this_job: bool = False  # The page is about the job, so its text can be used.


def is_general_page(url: str, wanted: str) -> bool:
    """True when ``url`` is a careers page or home page instead of the wanted job."""
    here, there = urlsplit(url), urlsplit(wanted)
    path = here.path.rstrip("/")
    if here.hostname == there.hostname and there.path.startswith(f"{path}/") and not here.query:
        return True
    last = re.sub(r"\.(?:html?|aspx?|php)$", "", path.rsplit("/", 1)[-1])
    return fold(last) in _GENERAL_PAGES and not here.query


def title_matches(job: CandidateJob, details: PostingDetails) -> bool:
    wanted = normal_title(job.title, job.location)
    if not wanted:
        return False
    shown = normal_title(details.title or "", job.location)
    if shown and fuzz.token_sort_ratio(wanted, shown) >= SAME_NAME:
        return True
    return any(contains_words(heading, wanted) for heading in details.headings)


def company_matches(job: CandidateJob, page: Page, details: PostingDetails) -> bool:
    wanted = normal_company(job.company)
    if not wanted:
        return False
    if (
        details.company
        and fuzz.token_set_ratio(wanted, normal_company(details.company)) >= SAME_NAME
    ):
        return True
    host = re.sub(r"[^a-z0-9]", "", (urlsplit(page.final_url).hostname or "").lower())
    text = " ".join([*details.headings, details.visible_text])
    return contains_words(text, wanted) or wanted.replace(" ", "") in host


def judge(
    job: CandidateJob, page: Page, details: PostingDetails, today: date, *, listed: bool
) -> Verdict:
    """``listed`` means that the employer's own feed shows the job as open now."""
    if page.status in {404, 410}:
        return Verdict("closed", "The job page no longer exists.")
    if not page.ok:
        return Verdict("unverified", "The job page did not open.")
    if details.is_wall:
        return Verdict("unverified", "The website asks for a sign-in before it shows the job.")

    same_title = title_matches(job, details)
    moved = url_key(page.final_url) != url_key(page.url)
    if moved and not same_title and is_general_page(page.final_url, page.url):
        return Verdict("closed", "The job page now leads to a general careers page.")
    if details.says_closed:
        return Verdict("closed", "The page says that the job is closed.")
    closes = details.closes_on or job.closes_on
    if closes and closes < today:
        return Verdict("closed", f"The closing date was {closes.isoformat()}.")

    if not same_title:
        return Verdict("unverified", "The page does not clearly show this job.")
    if not company_matches(job, page, details):
        return Verdict("unverified", "The page does not clearly name the company.", True)
    if details.has_apply_route:
        reason = "The job page is open and shows how to apply."
    elif listed:
        reason = "The job page is open and the company lists the job."
    elif closes:
        reason = f"The job page is open and the closing date is {closes.isoformat()}."
    else:
        return Verdict("unverified", "The page does not say how to apply.", True)
    return Verdict("confirmed_open", reason, True)

"""Stage 6: open, closed and unclear jobs (SPEC.md Section 11.6)."""

from __future__ import annotations

import asyncio
import html
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.check_employers import check_employers
from jobhelper.worker.pipeline.clean_results import (
    CleanJob,
    CleanResults,
    clean_results,
    fingerprint,
)
from jobhelper.worker.pipeline.plan_searches import plan_searches
from jobhelper.worker.pipeline.search_boards import ON_BOARD, search_boards
from jobhelper.worker.pipeline.urls import clean_url
from jobhelper.worker.pipeline.verify_postings import VerifiedResults, verify_postings
from jobhelper.worker.pipeline.web_research import web_research
from jobhelper.worker.services import Services
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from jobhelper.worker.sources.web import FetchError, Page
from tests.integration.pipeline_tools import NOW, FakeWeb, candidate, make_context

URL = "https://example-logistics.example.com/careers/jobs/4101"
BOARD = "https://qa.indeed.com/viewjob?jk=1"
ABOUT = "You will lead a shift team in our warehouse and plan the daily work. " * 8
APPLY = '<a href="/apply/4101">Apply now</a>'


def day(days: int) -> str:
    return (NOW.date() + timedelta(days=days)).isoformat()


def page(
    body: str = APPLY,
    title: str = "Operations Supervisor",
    company: str = "Example Logistics",
    data: dict[str, Any] | None = None,
) -> str:
    script = ""
    if data is not None:
        posting = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, **data}
        script = f'<script type="application/ld+json">{json.dumps(posting)}</script>'
    return (
        f"<html><head><title>{html.escape(title)}</title>{script}</head><body><main>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(company)}</p><p>{ABOUT}</p>{body}"
        "</main></body></html>"
    )


async def verify(
    folder: Path,
    pages: dict[str, Any],
    *jobs: CandidateJob,
    other_urls: list[str] | None = None,
    web: Any = None,
    **options: Any,
) -> tuple[Context, VerifiedResults]:
    context = make_context(folder, **options)
    context.services = Services(SampleBoards(SampleData()), web or FakeWeb(pages))
    wanted = context.request.parsed_payload().preferences.locations  # type: ignore[union-attr]
    items = [
        CleanJob(job=job, fingerprint=fingerprint(job, wanted), other_urls=other_urls or [])
        for job in jobs or [candidate(url=URL)]
    ]
    context.checkpoint.save("clean_results", CleanResults, CleanResults(jobs=items, removed={}))
    await verify_postings(context)
    return context, context.checkpoint.load("verify_postings", VerifiedResults)


async def state_of(folder: Path, answer: Any, job: CandidateJob | None = None) -> str:
    _, results = await verify(folder, {URL: answer}, job or candidate(url=URL))
    if not results.jobs:
        [reason] = results.removed
        return reason
    verification = results.jobs[0].job.verification
    assert verification is not None
    assert verification.evidence
    return verification.state


async def test_the_evidence_says_which_boards_showed_a_job_today(tmp_path: Path) -> None:
    flags = [f"{ON_BOARD}linkedin", f"{ON_BOARD}bayt"]
    shown = candidate(url=BOARD, flags=flags)
    _, results = await verify(tmp_path, {BOARD: FetchError("not_allowed")}, shown)
    [item] = results.jobs
    assert item.job.verification is not None
    assert item.job.verification.state == "unverified", "a listing is not an open page"
    assert item.job.verification.evidence == (
        "Bayt and LinkedIn showed this job in this search. "
        "The website does not allow automatic checks."
    )


async def test_a_board_does_not_keep_a_closed_job(tmp_path: Path) -> None:
    shown = candidate(url=URL, flags=[f"{ON_BOARD}linkedin"])
    _, results = await verify(tmp_path, {URL: 404}, shown)
    assert (results.jobs, results.removed) == ([], {"closed": 1})


async def test_openings_without_text_are_remembered(tmp_path: Path) -> None:
    job = candidate(url=BOARD, description_text="", flags=[f"{ON_BOARD}bayt"])
    _, results = await verify(tmp_path, {BOARD: FetchError("blocked")}, job)
    assert (results.jobs, results.removed) == ([], {"too_little_text": 1})
    assert [item.job.title for item in results.unread] == ["Operations Supervisor"]


CLOSED: dict[str, Any] = {
    "404": 404,
    "410": 410,
    "says closed": page(f"<p>We are no longer accepting applications.</p>{APPLY}"),
    "closing date passed": page(f"<p>Closing date: {day(-1)}</p>{APPLY}"),
    "closing date passed in data": page(data={"validThrough": day(-1)}),
    "redirected to careers": Page(
        URL, "https://example-logistics.example.com/careers", 200, page(title="Careers")
    ),
    "redirected home": Page(
        URL, "https://example-logistics.example.com/", 200, page(title="Welcome")
    ),
}
OPEN: dict[str, Any] = {
    "apply button": page(),
    "apply by email": page("<p>Send your CV to jobs@example-logistics.example.com</p>"),
    "future closing date": page(f"<p>Closing date: {day(5)}</p>"),
    "closes today": page(f"<p>Closing date: {day(0)}</p>"),
    "small title difference": page(title="Operations Supervisor - Doha"),
    "moved to a new address": Page(
        URL, "https://jobs.example.com/4101/operations-supervisor", 200, page()
    ),
}
UNCLEAR: dict[str, Any] = {
    "no way to apply": page(""),
    "another job": page(title="Pastry Chef"),
    "another company": page(company="Someone Else"),
    "sign-in page": "<h1>Sign in to continue</h1><p>Please sign in to see this page.</p>",
    "blocked": FetchError("blocked"),
    "robots": FetchError("not_allowed"),
    "timeout": FetchError("timeout"),
    "private address": FetchError("unsafe_address"),
    "server error": FetchError("server_error"),
}


@pytest.mark.parametrize("name", CLOSED)
async def test_closed_jobs_are_dropped(tmp_path: Path, name: str) -> None:
    assert await state_of(tmp_path, CLOSED[name]) == "closed"


@pytest.mark.parametrize("name", OPEN)
async def test_open_jobs_are_confirmed(tmp_path: Path, name: str) -> None:
    assert await state_of(tmp_path, OPEN[name]) == "confirmed_open"


@pytest.mark.parametrize("name", UNCLEAR)
async def test_unclear_pages_are_never_called_open(tmp_path: Path, name: str) -> None:
    job = candidate(url=URL)
    if name == "another company":
        job = candidate(url="https://board.example.org/jobs/1")
        _, results = await verify(tmp_path, {job.canonical_url: UNCLEAR[name]}, job)
        assert results.jobs[0].job.verification.state == "unverified"  # type: ignore[union-attr]
        return
    assert await state_of(tmp_path, UNCLEAR[name], job) == "unverified"


async def test_a_job_in_the_employers_feed_needs_no_apply_button(tmp_path: Path) -> None:
    job = candidate(url=URL, flags=["listed_by_employer"])
    assert await state_of(tmp_path, page(""), job) == "confirmed_open"


async def test_the_closing_date_from_a_job_board_also_counts(tmp_path: Path) -> None:
    assert await state_of(tmp_path, page(), candidate(url=URL, closes_on=day(-2))) == "closed"


async def test_page_facts_are_used(tmp_path: Path) -> None:
    data = {
        "description": f"<p>{ABOUT}</p>",
        "validThrough": day(9),
        "employmentType": "FULL_TIME",
        "hiringOrganization": {"name": "Example Logistics"},
        "identifier": "EL-9",
    }
    job = candidate(url=URL, closes_on=None, employment_type=None, description_text="Short")
    _, results = await verify(tmp_path, {URL: page(data=data)}, job)
    found = results.jobs[0].job
    assert found.description_text == ABOUT.strip()
    assert str(found.closes_on) == day(9)
    assert found.employment_type == "full_time"
    assert found.employer_job_id == "EL-9"
    assert found.apply_url == "https://example-logistics.example.com/apply/4101"
    assert found.flags == []


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"employmentType": "PART_TIME"}, "work_type"),
        ({"datePosted": day(-90)}, "too_old"),
        ({"jobLocation": {"address": {"addressCountry": "DE"}}}, "location"),
    ],
)
async def test_the_page_can_show_that_a_job_does_not_fit(
    tmp_path: Path, data: dict[str, Any], reason: str
) -> None:
    assert await state_of(tmp_path, page(data=data)) == reason


async def test_a_job_needs_300_characters_of_text(tmp_path: Path) -> None:
    short = "<h1>Operations Supervisor</h1><p>Example Logistics</p><p>Call us.</p>" + APPLY
    assert await state_of(tmp_path, short, candidate(url=URL, description_text="Short")) == (
        "too_little_text"
    )
    # Text from the job board is enough when the page has less.
    assert await state_of(tmp_path / "2", short) == "confirmed_open"


async def test_other_copies_are_tried(tmp_path: Path) -> None:
    copy = "https://www.bayt.com/en/qatar/jobs/5"
    pages = {BOARD: FetchError("blocked"), copy: page()}
    _, results = await verify(tmp_path, pages, candidate(url=BOARD), other_urls=[copy])
    assert results.jobs[0].job.verification.state == "confirmed_open"  # type: ignore[union-attr]
    assert results.jobs[0].posting_url == copy


async def test_the_employer_decides_when_copies_disagree(tmp_path: Path) -> None:
    web = FakeWeb({URL: 404, BOARD: page()})
    _, results = await verify(tmp_path, {}, candidate(url=URL), other_urls=[BOARD], web=web)
    assert results.removed == {"closed": 1}
    assert web.asked == [URL]
    # An old copy on a job board does not close the employer's job.
    own = candidate(url=BOARD, apply_url=URL)
    _, results = await verify(tmp_path / "2", {BOARD: 404, URL: page()}, own)
    assert results.jobs[0].job.verification.state == "confirmed_open"  # type: ignore[union-attr]


def suggested(**changes: Any) -> CandidateJob:
    return candidate(
        url=URL, **{"source": "web_research", "description_text": "", "posted_on": None, **changes}
    )


async def test_ai_suggestions_need_a_real_page(tmp_path: Path) -> None:
    for number, answer in enumerate((FetchError("network"), page(title="Pastry Chef"), 404)):
        _, results = await verify(tmp_path / str(number), {URL: answer}, suggested())
        assert results.jobs == []


async def test_the_page_names_the_job_not_the_ai(tmp_path: Path) -> None:
    data = {"hiringOrganization": {"name": "Example Logistics"}}
    invented = suggested(title="Director of Operations", company="Famous Airline")
    _, results = await verify(tmp_path, {URL: page(data=data)}, invented)
    job = results.jobs[0].job
    assert (job.title, job.company) == ("Operations Supervisor", "Example Logistics")


async def test_repeats_that_only_the_page_reveals_are_merged(tmp_path: Path) -> None:
    other = "https://gulf-board.example.org/job/9"
    data = {"hiringOrganization": {"name": "Example Logistics"}}
    unnamed = suggested(title="", company="").model_copy(
        update={"canonical_url": other, "source_url": other}
    )
    pages = {URL: page(), other: page(data=data)}
    _, results = await verify(tmp_path, pages, candidate(url=URL), unnamed)
    assert [item.job.canonical_url for item in results.jobs] == [URL]
    assert results.removed == {"duplicate": 1}


class StuckWeb(FakeWeb):
    async def get(self, url: str) -> Page:
        if "stuck" in url:
            self.clock.now += timedelta(hours=2)
            await asyncio.sleep(60)
        return await super().get(url)

    clock: Any = None


async def test_time_running_out_keeps_finished_work(tmp_path: Path) -> None:
    web = StuckWeb({URL: page()})
    context = make_context(tmp_path)
    web.clock = context.clock
    context.services = Services(SampleBoards(SampleData()), web)
    stuck = candidate(url="https://stuck.example.com/1", company="Stuck", title="Store Supervisor")
    items = [CleanJob(job=j, fingerprint="0" * 64) for j in (candidate(url=URL), stuck)]
    context.checkpoint.save("clean_results", CleanResults, CleanResults(jobs=items, removed={}))
    async with asyncio.timeout(5):
        await verify_postings(context)
    results = context.checkpoint.load("verify_postings", VerifiedResults)
    states = [item.job.verification.state for item in results.jobs]  # type: ignore[union-attr]
    assert states == ["confirmed_open", "unverified"]
    assert context.checkpoint.state.incomplete


async def test_fictional_postings_get_the_expected_state(tmp_path: Path) -> None:
    data = SampleData(today=lambda: NOW.date())
    context = make_context(
        tmp_path, services=Services(SampleBoards(data), SampleWeb(data), board_pause=lambda: 0)
    )
    for stage in (
        plan_searches,
        search_boards,
        check_employers,
        web_research,
        clean_results,
        verify_postings,
    ):
        await stage(context)
    results = context.checkpoint.load("verify_postings", VerifiedResults)
    by_url = {clean_url(p["url"]): p for p in reversed(data.postings)}
    kept = {by_url[clean_url(item.job.canonical_url)]["id"]: item for item in results.jobs}
    early = ("duplicate", "dropped:closed", "dropped:location", "dropped:too", "dropped:work_type")
    expected = {p["id"] for p in data.postings if not p["expected_outcome"].startswith(early)}
    assert set(kept) == expected
    for posting in data.postings:
        if posting["id"] in kept:
            verification = kept[posting["id"]].job.verification
            assert verification is not None
            assert verification.state == posting["expected_state"], posting["id"]
    assert results.removed == {"closed": 5, "not_found": 1, "too_little_text": 1}
    assert context.checkpoint.state.counts.open == len(kept) - 2

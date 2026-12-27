"""Stage 5: repeats, mismatches and ranking (SPEC.md Section 11.5)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.models import BatchPayload, CandidateJob, KnownJob
from jobhelper.worker.pipeline.check_employers import check_employers
from jobhelper.worker.pipeline.clean_results import (
    CleanResults,
    clean,
    clean_results,
    fingerprint,
    likely_same,
)
from jobhelper.worker.pipeline.plan_searches import plan_searches
from jobhelper.worker.pipeline.search_boards import search_boards
from jobhelper.worker.pipeline.urls import clean_url, url_key
from jobhelper.worker.pipeline.web_research import web_research
from jobhelper.worker.services import Services
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from tests.integration.pipeline_tools import NOW, candidate, load, make_context

TODAY = NOW.date()
OWN = "https://example-logistics.example.com/careers/jobs/4101"


def payload(known: list[KnownJob] | None = None, **preferences: Any) -> BatchPayload:
    return BatchPayload.model_validate(
        {
            "profile": load("profile"),
            "preferences": {**load("preferences"), **preferences},
            "employers": [],
            "known_jobs": [job.model_dump() for job in known or []],
        }
    )


def run(
    *jobs: CandidateJob, known: list[KnownJob] | None = None, **preferences: Any
) -> CleanResults:
    return clean(jobs, payload(known, **preferences), [], TODAY)


WANTED = payload().preferences.locations


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://E.com/jobs/1?utm_source=a&utm_medium=b", "https://e.com/jobs/1"),
        ("https://e.com/job?id=7&fbclid=x&gclid=y", "https://e.com/job?id=7"),
        ("https://e.com/job?reqId=A%2F7&ref=home", "https://e.com/job?reqId=A%2F7"),
        ("https://e.com/jobs#/view/12", "https://e.com/jobs#/view/12"),
        ("https://e.com/jobs/12#apply", "https://e.com/jobs/12"),
        ("https://e.com:443/x;jsessionid=AB12", "https://e.com/x"),
        ("https://e.com/jobs?position=77", "https://e.com/jobs?position=77"),
        (
            "https://qa.indeed.com/viewjob?jk=ab&tk=1&from=serp",
            "https://qa.indeed.com/viewjob?jk=ab",
        ),
        (
            "https://www.linkedin.com/jobs/view/9?position=1&pageNum=0&refId=x&trackingId=y",
            "https://www.linkedin.com/jobs/view/9",
        ),
    ],
)
def test_tracking_is_removed_and_job_ids_stay(url: str, expected: str) -> None:
    assert clean_url(url) == expected
    assert clean_url(expected) == expected


def test_addresses_are_compared_loosely() -> None:
    assert url_key("http://www.e.com/jobs/1/?b=2&a=1") == url_key("https://e.com/jobs/1?a=1&b=2")
    assert url_key("https://e.com/jobs/1") != url_key("https://e.com/jobs/2")


def test_the_same_address_is_one_job() -> None:
    result = run(candidate(url=OWN), candidate(url=f"{OWN}/?utm_source=x", title="", company=""))
    assert len(result.jobs) == 1
    assert result.removed == {"duplicate": 1}


def test_repeats_merge_and_the_employers_page_wins() -> None:
    board = candidate(
        url="https://indeed.example.com/viewjob?jk=1",
        company="Example Logistics W.L.L.",
        title="Operations Supervisor - Doha",
        salary_text="QAR 9,000",
        closes_on="2027-01-20",
    )
    own = candidate(url=OWN, source="company_site", posted_on=None, description_text="Own text")
    for order in ([board, own], [own, board]):
        [item] = run(*order).jobs
        assert item.job.canonical_url == OWN
        assert item.job.description_text == "Own text"
        assert item.job.salary_text == "QAR 9,000"
        assert item.job.closes_on == date(2027, 1, 20)
        assert item.job.posted_on == date(2026, 12, 20)
        assert item.other_urls == ["https://indeed.example.com/viewjob?jk=1"]


@pytest.mark.parametrize(
    ("changes", "same"),
    [
        ({"title": "Operation Supervisor"}, True),
        ({"title": "Operations Supervisor (Urgent)"}, True),
        ({"location": None}, True),
        ({"location": "Qatar"}, True),
        ({"company": "EXAMPLE LOGISTICS LLC"}, True),
        ({"title": "Supervisor"}, False),
        ({"title": "Senior Operations Supervisor"}, False),
        ({"title": "Operations Supervisor II"}, False),
        ({"location": "Al Khor, Qatar"}, False),
        ({"company": "Example Logistics Training"}, False),
        ({"company": ""}, False),
    ],
)
def test_only_likely_repeats_are_merged(changes: dict[str, Any], same: bool) -> None:
    other = candidate(url="https://bayt.example.com/jobs/5", **changes)
    assert likely_same(candidate(), other, WANTED) is same
    assert likely_same(other, candidate(), WANTED) is same


def test_two_openings_with_their_own_ids_stay_apart() -> None:
    first = candidate(url=OWN, employer_job_id="EL-1")
    second = candidate(url=f"{OWN}2", employer_job_id="EL-2")
    assert len(run(first, second).jobs) == 2


def test_jobs_without_names_are_not_merged_with_each_other() -> None:
    blank = {"company": "", "title": "", "location": None}
    first = candidate(url="https://a.example.com/1", **blank)
    second = candidate(url="https://b.example.com/2", **blank)
    assert len(run(first, second).jobs) == 2


def test_known_jobs_are_removed_by_address_or_fingerprint() -> None:
    other = "https://somewhere.example.com/9"
    by_address = KnownJob(fingerprint="0" * 64, canonical_url=OWN)
    by_print = KnownJob(fingerprint=fingerprint(candidate(), WANTED), canonical_url=other)
    copy = candidate(url="https://bayt.example.com/jobs/5")
    for known in (by_address, by_print):
        # The known page is hidden behind a repeat from another website.
        result = run(copy, candidate(url=OWN, source="company_site"), known=[known])
        assert result.jobs == []
        assert result.removed == {"duplicate": 1, "known": 1}


@pytest.mark.parametrize(
    ("job", "preferences", "reason"),
    [
        ({"location": "Berlin, Germany"}, {}, "location"),
        ({"posted_on": "2026-11-23"}, {}, "too_old"),
        ({"employment_type": "part_time"}, {}, "work_type"),
        ({}, {"avoid_companies": ["Example Logistics LLC"]}, "avoided"),
        ({"title": "Alcohol Store Supervisor"}, {"avoid_keywords": ["alcohol"]}, "avoided"),
        ({"description_text": "Night shift only"}, {"avoid_keywords": ["night shift"]}, "avoided"),
    ],
)
def test_clear_mismatches_are_removed(
    job: dict[str, Any], preferences: dict[str, Any], reason: str
) -> None:
    result = run(candidate(**job), **preferences)
    assert (result.jobs, result.removed) == ([], {reason: 1})


def test_unknown_is_kept_and_flagged() -> None:
    [item] = run(candidate(location=None, posted_on=None, employment_type=None)).jobs
    assert item.job.flags == ["location_unknown", "posted_unknown", "work_type_unknown"]
    [item] = run(candidate(posted_on="2026-11-24", employment_type="full_time, contract")).jobs
    assert item.job.flags == []
    [item] = run(candidate(location="Al Khor, Qatar")).jobs
    assert item.job.flags == ["other_city"]


def test_the_best_100_are_kept() -> None:
    weak = [
        candidate(url=f"https://e.example.com/{n}", company=f"Company {n}", title="Pastry Chef")
        for n in range(110)
    ]
    good = candidate(url="https://z.example.com/1")
    result = run(*weak, good)
    assert len(result.jobs) == 100
    assert result.jobs[0].job.title == "Operations Supervisor"
    assert result.removed == {"over_limit": 11}


async def test_fictional_repeats_merge_as_expected(tmp_path: Path) -> None:
    data = SampleData(today=lambda: TODAY)
    services = Services(SampleBoards(data), SampleWeb(data), board_pause=lambda: 0)
    context = make_context(tmp_path, services=services)
    for stage in (plan_searches, search_boards, check_employers, web_research, clean_results):
        await stage(context)
    result = context.checkpoint.load("clean_results", CleanResults)
    # p09 is p08 with tracking added, so the first posting with an address gives it its name.
    ids = {clean_url(p["url"]): p["id"] for p in reversed(data.postings)}
    kept = {ids.get(clean_url(item.job.canonical_url), "invented") for item in result.jobs}
    gone_here = ("duplicate_of", "dropped:location", "dropped:too_old", "dropped:work_type")
    expected = {p["id"] for p in data.postings if not p["expected_outcome"].startswith(gone_here)}
    assert kept == expected | {"invented"}
    repeats = sum(p["expected_outcome"].startswith("duplicate_of") for p in data.postings)
    assert result.removed == {
        "duplicate": result.removed["duplicate"],
        "location": 1,
        "too_old": 1,
        "work_type": 1,
    }
    assert result.removed["duplicate"] >= repeats
    counts = context.checkpoint.state.counts
    assert counts.unique == len(result.jobs)
    assert counts.found == counts.unique + sum(result.removed.values())

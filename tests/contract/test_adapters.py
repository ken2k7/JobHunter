"""Every career-site adapter must follow the same rules (SPEC.md Section 11.3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest

from jobhelper.shared.config import load_worker_config
from jobhelper.shared.models import CandidateJob, PreferredLocation
from jobhelper.worker.sources.ats import all_adapters
from jobhelper.worker.sources.ats.base import AdapterError, CareerSiteAdapter, JobQuery
from jobhelper.worker.sources.web import FetchError
from tests.integration.pipeline_tools import ROOT, FakeWeb, saved

QUERY = JobQuery(
    company="Example Logistics",
    titles=("Operations Supervisor", "Warehouse Manager"),
    locations=[PreferredLocation(country="Qatar", cities=["Doha"])],
)
SR = "https://api.smartrecruiters.com/v1/companies/ExampleLogistics/postings"
WD = "https://example.wd3.myworkdayjobs.com"
SF = "https://careers.example-logistics.example.com"
ORACLE = "https://example.fa.em2.oraclecloud.com"


def oracle_url(keyword: str) -> str:
    return (
        f"{ORACLE}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
        "&expand=requisitionList.secondaryLocations"
        f"&finder=findReqs;siteNumber=CX_1,keyword={keyword},limit=25"
    )


@dataclass
class Case:
    adapter: str
    careers_url: str
    config: dict[str, str]
    pages: dict[str, Any]
    empty: Any  # The same system when it has no jobs.
    url: str
    apply_url: str | None
    job_id: str | None
    posted_on: date | None = None
    closes_on: date | None = None
    employment_type: str | None = "full_time"
    embedded: str = ""  # A company page that shows the career system.
    jobs: int = 2
    extra: dict[str, Any] = field(default_factory=dict)


CASES = [
    Case(
        "greenhouse",
        "https://boards.greenhouse.io/examplelogistics",
        {"board": "examplelogistics"},
        {
            "https://boards-api.greenhouse.io/v1/boards/examplelogistics/jobs?content=true": saved(
                "greenhouse.json"
            )
        },
        {"jobs": [], "meta": {"total": 0}},
        "https://boards.greenhouse.io/examplelogistics/jobs/127817",
        None,
        "EL-50",
        employment_type=None,
        embedded='<script src="https://boards.greenhouse.io/embed/job_board/js?for=examplelogistics">',
    ),
    Case(
        "lever",
        "https://jobs.lever.co/examplelogistics",
        {"site": "examplelogistics"},
        {"https://api.lever.co/v0/postings/examplelogistics?mode=json": saved("lever.json")},
        [],
        "https://jobs.lever.co/examplelogistics/5ac21346-8e0c-4494-8e7a-3eb92ff77902",
        "https://jobs.lever.co/examplelogistics/5ac21346-8e0c-4494-8e7a-3eb92ff77902/apply",
        "5ac21346-8e0c-4494-8e7a-3eb92ff77902",
        embedded='<a href="https://jobs.lever.co/examplelogistics/abc">Apply</a>',
    ),
    Case(
        "ashby",
        "https://jobs.ashbyhq.com/examplelogistics",
        {"board": "examplelogistics"},
        {"https://api.ashbyhq.com/posting-api/job-board/examplelogistics": saved("ashby.json")},
        {"apiVersion": "1", "jobs": []},
        "https://jobs.ashbyhq.com/examplelogistics/a1",
        "https://jobs.ashbyhq.com/examplelogistics/a1/application",
        None,
        posted_on=date(2026, 12, 20),
        embedded='<iframe src="https://jobs.ashbyhq.com/examplelogistics?embed=js"></iframe>',
    ),
    Case(
        "recruitee",
        "https://examplelogistics.recruitee.com/",
        {"company": "examplelogistics"},
        {"https://examplelogistics.recruitee.com/api/offers/": saved("recruitee.json")},
        {"offers": []},
        "https://examplelogistics.recruitee.com/o/job-1",
        "https://examplelogistics.recruitee.com/o/job-1/c/new",
        "1",
        posted_on=date(2026, 12, 20),
        closes_on=date(2027, 1, 20),
        embedded='<a href="https://examplelogistics.recruitee.com/o/job-1">Job</a>',
    ),
    Case(
        "workable",
        "https://apply.workable.com/examplelogistics/",
        {"account": "examplelogistics"},
        {
            "https://www.workable.com/api/accounts/examplelogistics?details=true": saved(
                "workable.json"
            )
        },
        {"name": "Example Logistics", "description": "", "jobs": []},
        "https://examplelogistics.workable.com/jobs/OPS01",
        "https://examplelogistics.workable.com/jobs/OPS01/candidates/new",
        "OPS01",
        posted_on=date(2026, 12, 20),
        embedded='<a href="https://examplelogistics.workable.com/jobs/OPS01">Job</a>',
    ),
    Case(
        "smartrecruiters",
        "https://careers.smartrecruiters.com/ExampleLogistics",
        {"company": "ExampleLogistics"},
        {
            f"{SR}?limit=100&offset=0": saved("smartrecruiters_list.json"),
            f"{SR}/7001": saved("smartrecruiters_detail.json"),
            f"{SR}/7003": saved("smartrecruiters_detail.json"),
        },
        {"limit": 100, "offset": 0, "totalFound": 0, "content": []},
        "https://jobs.smartrecruiters.com/ExampleLogistics/7001?oga=true",
        "https://jobs.smartrecruiters.com/ExampleLogistics/7001?oga=true",
        "7001",
        posted_on=date(2026, 12, 20),
        embedded='<a href="https://jobs.smartrecruiters.com/ExampleLogistics/7001">Job</a>',
    ),
    Case(
        "workday",
        f"{WD}/en-US/Careers",
        {"host": "example.wd3.myworkdayjobs.com", "tenant": "example", "site": "Careers"},
        {
            f"{WD}/wday/cxs/example/Careers/jobs": saved("workday_list.json"),
            f"{WD}/wday/cxs/example/Careers/job/Doha-Qatar/Operations-Supervisor_R-100": saved(
                "workday_detail.json"
            ),
        },
        {"total": 0, "jobPostings": []},
        f"{WD}/Careers/job/Doha-Qatar/Operations-Supervisor_R-100",
        None,
        "R-100",
        embedded=f'<a href="{WD}/Careers">Jobs</a>',
        jobs=1,
        extra={"relative_date": True},
    ),
    Case(
        "oracle",
        f"{ORACLE}/hcmUI/CandidateExperience/en/sites/CX_1/requisitions",
        {"host": "example.fa.em2.oraclecloud.com", "site": "CX_1"},
        {
            oracle_url("Operations%20Supervisor"): saved("oracle.json"),
            oracle_url("Warehouse%20Manager"): {"items": [{"requisitionList": []}]},
        },
        {"items": [{"TotalJobsCount": 0, "requisitionList": []}]},
        f"{ORACLE}/hcmUI/CandidateExperience/en/sites/CX_1/job/300100",
        None,
        "300100",
        posted_on=date(2026, 12, 20),
        employment_type=None,
        embedded=f'<a href="{ORACLE}/hcmUI/CandidateExperience/en/sites/CX_1/jobs">Jobs</a>',
        jobs=1,
    ),
    Case(
        "successfactors",
        "https://career5.successfactors.eu",
        {"host": "careers.example-logistics.example.com"},
        {
            f"{SF}/sitemap.xml": saved("successfactors_sitemap.xml"),
            f"{SF}/job/Doha-Operations-Supervisor/900100/": saved("job_page.html"),
        },
        "<urlset></urlset>",
        f"{SF}/job/Doha-Operations-Supervisor/900100/",
        f"{SF}/apply/1",
        "900100",
        posted_on=date(2026, 12, 20),
        closes_on=date(2027, 1, 20),
        embedded='<script src="https://rmkcdn.successfactors.com/x.js"></script>',
        jobs=1,
    ),
]
by_name = pytest.mark.parametrize("case", CASES, ids=lambda case: case.adapter)


def adapter(name: str, web: FakeWeb) -> CareerSiteAdapter:
    return next(a for a in all_adapters(web) if a.name == name)


async def list_jobs(case: Case, web: FakeWeb, **config: str) -> list[CandidateJob]:
    return await adapter(case.adapter, web).list_jobs({**case.config, **config}, QUERY)


@by_name
def test_the_system_is_recognised_from_the_address_or_the_page(case: Case) -> None:
    web = FakeWeb()
    for url, page in (
        (case.careers_url, ""),
        ("https://careers.example-logistics.example.com/jobs", case.embedded),
    ):
        first = next(m for a in all_adapters(web) if (m := a.detect(url, page)))
        assert first.adapter == case.adapter
        if case.adapter != "successfactors" or page:
            assert first.config == case.config
    assert web.asked == []


@by_name
async def test_saved_answers_become_jobs(case: Case) -> None:
    jobs = await list_jobs(case, FakeWeb(case.pages))
    assert len(jobs) == case.jobs
    job = jobs[0]  # The closest title comes first.
    assert (job.title, job.company, job.source) == (
        "Operations Supervisor",
        "Example Logistics",
        "company_site",
    )
    assert (job.canonical_url, job.apply_url) == (case.url, case.apply_url)
    assert "Doha" in (job.location or "")
    assert not any("Berlin" in (j.location or "") for j in jobs)
    assert not any("hidden" in j.title for j in jobs)
    assert job.employer_job_id == case.job_id
    assert job.closes_on == case.closes_on
    assert job.employment_type == case.employment_type
    if not case.extra.get("relative_date"):
        assert job.posted_on == case.posted_on
    for words in ("Lead a shift team", "Plan daily dispatches", "Check stock records"):
        assert words in job.description_text or case.adapter == "workday"
    assert "<" not in job.description_text
    assert "&lt;" not in job.description_text


@by_name
async def test_no_jobs_and_a_changed_answer_are_different(case: Case) -> None:
    listing = {url for url in case.pages if "/job/" not in url and not url.endswith("/7001")}
    assert await list_jobs(case, FakeWeb(dict.fromkeys(listing, case.empty))) == []
    if case.adapter != "successfactors":  # Its sitemap is not JSON.
        with pytest.raises(AdapterError):
            await list_jobs(case, FakeWeb({url: {"message": "New format"} for url in listing}))


@by_name
async def test_errors_are_not_hidden(case: Case) -> None:
    listing = {url for url in case.pages if "/job/" not in url}
    with pytest.raises((AdapterError, FetchError)):
        await list_jobs(case, FakeWeb())  # 404: the company moved away.
    for error in (500, FetchError("blocked"), "<html>Sign in</html>"):
        if case.adapter == "successfactors" and isinstance(error, str):
            continue
        with pytest.raises(FetchError):
            await list_jobs(case, FakeWeb(dict.fromkeys(listing, error)))


@by_name
@pytest.mark.parametrize("value", ["", "../admin", "a/b", "evil.example.com#", "a?b=c", "x y"])
async def test_unsafe_settings_are_refused_before_any_request(case: Case, value: str) -> None:
    for name in case.config:
        web = FakeWeb(case.pages)
        with pytest.raises(AdapterError):
            await list_jobs(case, web, **{name: value})
        assert web.asked == []


async def test_hosts_of_shared_systems_cannot_be_replaced() -> None:
    for case in CASES:
        if case.adapter in {"workday", "oracle"}:
            web = FakeWeb(case.pages)
            with pytest.raises(AdapterError):
                await list_jobs(case, web, host="evil.example.com")
            assert web.asked == []


async def test_lever_in_europe_uses_the_european_address() -> None:
    web = FakeWeb({"https://api.eu.lever.co/v0/postings/sample?mode=json": []})
    lever = adapter("lever", web)
    match = lever.detect("https://jobs.eu.lever.co/sample/1", "")
    assert match is not None
    assert await lever.list_jobs(match.config, QUERY) == []


async def test_only_the_closest_titles_are_opened() -> None:
    web = FakeWeb(CASES[5].pages)
    few = JobQuery(QUERY.company, QUERY.titles, QUERY.locations, limit=1)
    jobs = await adapter("smartrecruiters", web).list_jobs(CASES[5].config, few)
    assert [job.title for job in jobs] == ["Operations Supervisor"]
    assert len(web.asked) == 2


# --- Any other careers page ---

SITE = "https://example-logistics.example.com"


async def generic(web: FakeWeb) -> list[CandidateJob]:
    return await adapter("generic", web).list_jobs({"url": f"{SITE}/careers"}, QUERY)


async def test_structured_data_is_used_first() -> None:
    web = FakeWeb({f"{SITE}/careers": saved("careers_with_data.html")})
    jobs = await generic(web)
    assert [job.title for job in jobs] == ["Operations Supervisor", "Payroll Clerk"]
    assert jobs[0].canonical_url == f"{SITE}/careers/jobs/1"
    assert jobs[0].employer_job_id == "EL-1"
    assert jobs[0].salary_text == "QAR 9000 to 11000 a month"
    assert web.asked == [f"{SITE}/careers"]


async def test_links_that_look_like_jobs_are_opened() -> None:
    web = FakeWeb(
        {
            f"{SITE}/careers": saved("careers_with_links.html"),
            f"{SITE}/careers/jobs/1": saved("job_page.html"),
            f"{SITE}/careers/jobs/2": FetchError("timeout"),
        }
    )
    [job] = await generic(web)
    assert (job.title, job.location) == ("Operations Supervisor", "Doha, Qatar")
    assert job.apply_url == f"{SITE}/apply/1"
    opened = set(web.asked)
    assert f"{SITE}/careers/login" not in opened
    assert not any("elsewhere" in url or url.endswith(".pdf") for url in opened)


async def test_the_sitemap_is_used_when_there_are_no_links() -> None:
    page = f"<main><h1>Careers</h1><p>{'We are a made-up company. ' * 12}</p></main>"
    sitemap = (
        f"<urlset><url><loc>{SITE}/careers/jobs/1</loc></url>"
        f"<url><loc>https://elsewhere.example.org/jobs/9</loc></url></urlset>"
    )
    web = FakeWeb(
        {
            f"{SITE}/careers": page,
            f"{SITE}/sitemap.xml": sitemap,
            f"{SITE}/careers/jobs/1": saved("job_page.html"),
        }
    )
    assert [job.title for job in await generic(web)] == ["Operations Supervisor"]


async def test_the_browser_is_used_only_for_an_empty_page() -> None:
    empty = "<html><body><div id='app'></div></body></html>"
    data = saved("careers_with_data.html")
    web = FakeWeb({f"{SITE}/careers": empty}, rendered={f"{SITE}/careers": data})
    assert len(await generic(web)) == 2
    assert web.asked == [f"{SITE}/careers", f"browser {SITE}/careers"]


# --- Settings ---


def test_only_confirmed_adapters_are_on_and_the_others_are_documented() -> None:
    settings = load_worker_config(ROOT / "no-such-file.toml").adapters
    assert set(settings) == {a.name for a in all_adapters(FakeWeb())}
    off = {name for name, enabled in settings.items() if not enabled}
    assert off == {"smartrecruiters", "workday", "oracle", "successfactors"}
    decisions = (ROOT / "docs" / "decisions.md").read_text(encoding="utf-8")
    for name in off:
        assert f"`{name}`" in decisions

"""Stages 3 and 4: company websites and web research."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.models import Preferences
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.briefs import research_briefs
from jobhelper.worker.pipeline.check_employers import EmployerResults, check_employers
from jobhelper.worker.pipeline.plan_searches import plan_searches
from jobhelper.worker.pipeline.search_boards import SourceResults, search_boards
from jobhelper.worker.pipeline.web_research import web_research
from jobhelper.worker.services import Services
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from jobhelper.worker.sources.web import FetchError, Page
from tests.integration.pipeline_tools import NOW, FakeWeb, load, make_context, saved

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/examplelogistics/jobs?content=true"
CAREERS = "https://example-logistics.example.com/careers"
ALL_OFF = {"boards": dict.fromkeys(["linkedin", "indeed", "bayt"], False)}


def employer(number: int = 1, **changes: Any) -> dict[str, Any]:
    return {**load("employers")[0], "id": f"emp_{number:02}", "careers_url": CAREERS, **changes}


def sample_services() -> Services:
    data = SampleData(today=lambda: NOW.date())
    return Services(SampleBoards(data), SampleWeb(data), board_pause=lambda: 0)


async def check(
    folder: Path, web: Any, employers: list[Any], **options: Any
) -> tuple[Context, Any]:
    context = make_context(
        folder, services=Services(SampleBoards(SampleData()), web), employers=employers, **options
    )
    await plan_searches(context)
    await check_employers(context)
    return context, context.checkpoint.load("check_employers", EmployerResults)


async def test_the_career_system_is_found_and_remembered(tmp_path: Path) -> None:
    embed = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=examplelogistics">'
    page = f"<main>{'We are a made-up company. ' * 12}</main>{embed}</script>"
    web = FakeWeb({CAREERS: page, GREENHOUSE: saved("greenhouse.json")})
    context, results = await check(tmp_path, web, [employer()])
    [found] = results.checks
    assert (found.result, found.jobs_found, found.adapter) == ("ok", 2, "greenhouse")
    assert found.adapter_config == {"board": "examplelogistics"}
    assert context.checkpoint.state.counts.found == 2

    # Next time the page itself is not needed.
    web = FakeWeb({GREENHOUSE: saved("greenhouse.json")})
    known = employer(adapter=found.adapter, adapter_config=found.adapter_config)
    _, results = await check(tmp_path / "second", web, [known])
    assert results.checks[0].result == "ok"
    assert web.asked == [GREENHOUSE]


async def test_an_outdated_career_system_is_detected_again(tmp_path: Path) -> None:
    web = FakeWeb({CAREERS: saved("careers_with_data.html")})
    old = employer(adapter="greenhouse", adapter_config={"board": "examplelogistics"})
    _, results = await check(tmp_path, web, [old])
    [found] = results.checks
    assert (found.result, found.adapter, found.adapter_config) == ("ok", "generic", {})


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        (FetchError("blocked"), "needs_manual_check"),
        (FetchError("not_allowed"), "needs_manual_check"),
        (404, "needs_manual_check"),
        (FetchError("timeout"), "failed"),
        (FetchError("unsafe_address"), "failed"),
        (503, "failed"),
        (f"<main>{'We have no open jobs today. ' * 12}</main>", "no_jobs"),
    ],
)
async def test_every_problem_is_recorded_and_the_batch_continues(
    tmp_path: Path, answer: Any, result: str
) -> None:
    good = "https://other.example.com/careers"
    web = FakeWeb({CAREERS: answer, good: saved("careers_with_data.html")})
    both = [employer(), employer(2, careers_url=good, name="Other")]
    context, results = await check(tmp_path, web, both)
    assert [c.result for c in results.checks] == [result, "ok"]
    assert not context.checkpoint.state.incomplete


async def test_a_switched_off_system_needs_a_person(tmp_path: Path) -> None:
    link = '<a href="https://example.wd3.myworkdayjobs.com/Careers">Jobs</a>'
    web = FakeWeb({CAREERS: f"<main>{'We are a made-up company. ' * 12}{link}</main>"})
    _, results = await check(tmp_path, web, [employer()])
    [found] = results.checks
    assert found.result == "needs_manual_check"
    assert "Workday" in found.detail
    assert not any("myworkdayjobs" in url for url in web.asked)


async def test_some_employers_are_not_opened(tmp_path: Path) -> None:
    web = FakeWeb()
    employers = [
        employer(1, enabled=False),
        employer(2, careers_url=None),
        employer(3, name="Avoid Me LLC"),
    ]
    avoid = {"avoid_companies": ["avoid me llc"]}
    _, results = await check(tmp_path, web, employers, preferences=avoid)
    assert [(c.employer_id, c.result) for c in results.checks] == [
        ("emp_02", "skipped"),
        ("emp_03", "skipped"),
    ]
    assert web.asked == []


class SlowWeb(FakeWeb):
    """Counts how many pages are open at once, and never answers for one address."""

    def __init__(self, on_stuck: Any) -> None:
        super().__init__()
        self.on_stuck = on_stuck
        self.active = self.most = 0

    async def get(self, url: str) -> Page:
        self.active += 1
        self.most = max(self.most, self.active)
        try:
            if "stuck" in url:
                self.on_stuck()
                await asyncio.sleep(60)
            await asyncio.sleep(0)
            return Page(url, url, 200, saved("careers_with_data.html"))
        finally:
            self.active -= 1


async def test_eight_at_once_and_finished_work_survives_the_time_limit(tmp_path: Path) -> None:
    clock: list[Any] = []
    web = SlowWeb(lambda: clock[0].__setattr__("now", NOW.replace(hour=20)))
    employers = [
        employer(n, name=f"Company {n}", careers_url=f"https://c{n}.example.com/careers")
        for n in range(1, 13)
    ]
    employers.append(employer(99, name="Stuck", careers_url="https://stuck.example.com/careers"))
    context = make_context(
        tmp_path, services=Services(SampleBoards(SampleData()), web), employers=employers
    )
    clock.append(context.clock)
    await plan_searches(context)
    async with asyncio.timeout(5):
        await check_employers(context)
    results = context.checkpoint.load("check_employers", EmployerResults)
    assert web.most == 8
    assert "emp_99" in results.unfinished
    assert len(results.checks) + len(results.unfinished) == 13
    assert len(results.checks) >= 5
    assert context.checkpoint.state.incomplete


async def test_cancelling_stops_the_employer_checks(tmp_path: Path) -> None:
    context = make_context(tmp_path, employers=[employer(careers_url="https://stuck.example.com")])
    context.services = Services(SampleBoards(SampleData()), SlowWeb(context.cancel.cancel))
    await plan_searches(context)
    async with asyncio.timeout(5):
        with pytest.raises(EngineError, match="cancelled"):
            await check_employers(context)


# --- Stage 4 ---


def wishes(*countries: str, batch_size: int = 10) -> Preferences:
    places = [{"country": country, "cities": []} for country in countries]
    return Preferences.model_validate(
        {**load("preferences"), "locations": places, "batch_size": batch_size}
    )


def test_searches_name_the_job_boards_of_each_country() -> None:
    assert "GulfTalent" in research_briefs(Preferences.model_validate(load("preferences")))[2]
    kenya = research_briefs(wishes("Kenya"))[2]
    assert "BrighterMonday" in kenya
    assert "GulfTalent" not in kenya
    both = research_briefs(wishes("Qatar", "Germany"))[2]
    assert "GulfTalent" in both
    assert "StepStone" in both
    unknown = research_briefs(wishes("Iceland"))[2]
    assert "job boards that are popular there" in unknown


@pytest.mark.parametrize(("size", "number"), [(5, 3), (10, 5), (15, 6)])
def test_more_wanted_jobs_mean_more_briefs(size: int, number: int) -> None:
    briefs = research_briefs(wishes("Qatar", batch_size=size))
    assert len(set(briefs)) == number
    assert "local employers" in briefs[1]


def test_each_country_gets_a_search_of_its_own() -> None:
    briefs = research_briefs(wishes("Qatar", "Germany", "Kenya", "Poland", batch_size=5))
    own = [b for b in briefs if "other names for the same work" in b]
    assert [b.split("work, in ")[1].split(".")[0] for b in own] == ["Qatar", "Germany", "Kenya"]


async def test_the_ai_is_told_what_is_known_but_not_about_the_large_boards(tmp_path: Path) -> None:
    before = "https://old-employer.example.com/jobs/7"
    known = [
        {"fingerprint": "a" * 64, "canonical_url": before},
        {"fingerprint": "b" * 64, "canonical_url": "https://www.linkedin.com/jobs/view/7"},
        {"fingerprint": "c" * 64, "canonical_url": "https://www.gulftalent.com/jobs/7"},
    ]
    engine = Remembering()
    context = make_context(tmp_path, services=sample_services(), engine=engine, known_jobs=known)
    await run_all_sources(context)
    asked = [prompt for name, prompt in engine.prompts if name == "web_research"]
    assert len(asked) == 5
    assert all(before in prompt and "gulftalent.com/jobs/7" in prompt for prompt in asked)
    assert not any("linkedin.com" in prompt for prompt in asked)


class Remembering(MockEngine):
    def __init__(self) -> None:
        super().__init__()
        self.prompts: list[tuple[str, str]] = []

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.prompts.append((task.name, task.prompt))
        return await super().run(task, cancel)


async def run_all_sources(context: Context) -> SourceResults:
    for stage in (plan_searches, search_boards, check_employers, web_research):
        await stage(context)
    return context.checkpoint.load("web_research", SourceResults)


async def test_the_sample_sources_return_every_fictional_posting(tmp_path: Path) -> None:
    context = make_context(tmp_path, services=sample_services())
    results = await run_all_sources(context)
    found = {job.source_url for job in results.jobs}
    assert "https://invented-by-ai.example.com/jobs/1" in found
    employers = context.checkpoint.load("check_employers", EmployerResults)
    boards = context.checkpoint.load("search_boards", SourceResults)
    found |= {job.source_url for job in (*employers.jobs, *boards.jobs)}
    assert {p["url"] for p in SampleData().postings} <= found
    states = {c.employer_id: c.result for c in employers.checks}
    assert states["emp_06"] == "needs_manual_check"
    assert "skipped" in states.values()
    assert not context.checkpoint.state.incomplete


async def test_web_research_returns_addresses_without_trusted_text(tmp_path: Path) -> None:
    context = make_context(tmp_path, services=sample_services())
    results = await run_all_sources(context)
    assert all(job.description_text == "" for job in results.jobs)
    assert all(job.verification is None for job in results.jobs)


async def test_a_failed_web_search_makes_the_result_partial(tmp_path: Path) -> None:
    context = make_context(tmp_path, services=sample_services(), engine=MockEngine("partial"))
    results = await run_all_sources(context)
    assert results.jobs == []
    assert [f.source for f in results.failures] == ["Web search"]
    assert context.checkpoint.state.incomplete


async def test_web_research_can_be_switched_off(tmp_path: Path) -> None:
    engine = MockEngine()
    context = make_context(
        tmp_path,
        services=sample_services(),
        engine=engine,
        config={"sources": {"web_research": False}},
    )
    results = await run_all_sources(context)
    assert (results.jobs, results.failures) == ([], [])
    assert "web_research" not in engine.calls

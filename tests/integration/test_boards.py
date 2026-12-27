from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import jobspy
import pandas as pd
import pytest

from jobhelper.shared.answers import PlannedSearch
from jobhelper.shared.engines.base import AIResult, AITask, CancelToken
from jobhelper.shared.engines.mock import MockEngine, read_tag
from jobhelper.shared.models import Preferences
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.clean_results import mismatch
from jobhelper.worker.pipeline.plan_searches import batch_payload, plan_searches, tidy_searches
from jobhelper.worker.pipeline.search_boards import SourceResults, search_boards, shown_by
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import (
    BoardPage,
    BoardQuery,
    JobSpyBoards,
    boards_for_country,
)
from jobhelper.worker.sources.sample import SampleBoards, SampleData
from tests.integration.pipeline_tools import NOW, FakeWeb, candidate, load, make_context

ALL_ON = dict.fromkeys(
    ["linkedin", "indeed", "bayt", "naukri", "seek", "hellowork", "bdjobs", "zip_recruiter"], True
)
QUERY = BoardQuery("Operations Supervisor", "Doha", "Qatar", 30, read_descriptions=True)


def saved_searches(context: Context) -> list[PlannedSearch]:
    return context.checkpoint.load("plan_searches", list[PlannedSearch])


def search(title: str, city: str | None = "Doha", country: str = "Qatar") -> PlannedSearch:
    return PlannedSearch(title=title, alternative_titles=[], city=city, country=country, boards=[])


# --- Stage 1 ---


async def test_searches_come_from_the_ai(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    await plan_searches(context)
    assert len(saved_searches(context)) == 10


async def test_simple_searches_are_used_when_the_ai_answer_is_invalid(tmp_path: Path) -> None:
    context = make_context(tmp_path, engine=MockEngine("invalid_output"))
    await plan_searches(context)
    titles = [(s.title, s.city) for s in saved_searches(context)]
    assert titles == [("Operations Supervisor", "Doha"), ("Warehouse Manager", "Doha")]


# --- Instructions for one search ---

GERMANY = "Jobs in Germany please, where the company helps with the visa."


class ListeningEngine(MockEngine):
    """Understands ``GERMANY``, and plans searches in two countries."""

    def __init__(self, **answer: Any) -> None:
        super().__init__()
        self.answer = answer
        self.prompts: dict[str, str] = {}

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.prompts[task.name] = task.prompt
        result = await super().run(task, cancel)
        if task.name == "read_instructions":
            return AIResult(data={**result.data, **self.answer})
        if task.name == "plan_searches":
            places = [("Hamburg", "Germany"), ("Doha", "Qatar")]
            found = [search("Lagerleiter", *place).model_dump() for place in places]
            return AIResult(data={"searches": found})
        return result


async def test_instructions_change_the_places_of_this_search(tmp_path: Path) -> None:
    engine = ListeningEngine(
        locations=[{"country": "Germany", "cities": []}],
        must_have=["visa support"],
        posted_within_days=0,
    )
    context = make_context(tmp_path, engine=engine, instructions=GERMANY)
    await plan_searches(context)
    assert [(s.city, s.country) for s in saved_searches(context)] == [("Hamburg", "Germany")]
    # Every later step uses the same preferences. What Dad did not mention stays.
    preferences = batch_payload(context).preferences
    assert [place.country for place in preferences.locations] == ["Germany"]
    assert (preferences.must_have, preferences.posted_within_days) == (["visa support"], 1)
    assert preferences.target_roles == load("preferences")["target_roles"]
    today = NOW.date()
    german = candidate(location="München, Deutschland", posted_on="2026-12-24")
    assert mismatch(german, preferences, today) is None
    assert mismatch(candidate(location="Doha, Qatar"), preferences, today) == "location"
    assert GERMANY in read_tag(engine.prompts["plan_searches"], "this_search")
    assert context.checkpoint.state.warnings == []


async def test_an_answer_without_places_or_roles_keeps_the_saved_ones(tmp_path: Path) -> None:
    engine = ListeningEngine(locations=[], target_roles=[])
    context = make_context(tmp_path, engine=engine, instructions="Only day shifts")
    await plan_searches(context)
    assert batch_payload(context).preferences == Preferences.model_validate(load("preferences"))


async def test_a_named_country_is_found_without_the_ai(tmp_path: Path) -> None:
    context = make_context(tmp_path, engine=MockEngine("invalid_output"), instructions=GERMANY)
    await plan_searches(context)
    assert {(s.city, s.country) for s in saved_searches(context)} == {(None, "Germany")}
    [warning] = context.checkpoint.state.warnings
    assert warning.startswith("I could not fully read your instructions.")


async def test_without_instructions_the_ai_is_not_asked_about_them(tmp_path: Path) -> None:
    engine = MockEngine()
    await plan_searches(make_context(tmp_path, engine=engine))
    assert engine.calls == ["plan_searches"]


def test_repeats_and_other_places_are_removed() -> None:
    preferences = Preferences.model_validate(load("preferences"))
    found = [
        search("Operations Supervisor"),
        search("operations  SUPERVISOR"),
        search("Operations Supervisor", "Berlin", "Germany"),
        search("Operations Supervisor", "Dukhan"),
        search("Warehouse Manager", None),
    ]
    kept = [(s.title, s.city) for s in tidy_searches(found, preferences)]
    assert kept == [("Operations Supervisor", "Doha"), ("Warehouse Manager", None)]
    moving = preferences.model_copy(update={"open_to_relocation": True})
    assert ("Operations Supervisor", "Dukhan") in [
        (s.title, s.city) for s in tidy_searches(found, moving)
    ]


# --- Choosing boards ---


@pytest.mark.parametrize(
    ("country", "expected"),
    [
        ("Qatar", ["linkedin", "indeed", "bayt"]),
        ("UAE", ["linkedin", "indeed", "bayt"]),
        ("India", ["linkedin", "indeed", "naukri"]),
        ("Germany", ["linkedin", "indeed"]),
    ],
)
def test_boards_follow_the_country(country: str, expected: list[str]) -> None:
    assert boards_for_country(country, ALL_ON) == expected


def test_boards_can_be_switched_off() -> None:
    assert boards_for_country("Qatar", {**ALL_ON, "linkedin": False}) == ["indeed", "bayt"]
    assert boards_for_country("Qatar", {}) == []


# --- JobSpy ---


def frame(rows: list[dict[str, Any]], **attrs: Any) -> pd.DataFrame:
    result = pd.DataFrame(rows)
    result.attrs = {"errors": {}, "warnings": {}, **attrs}
    return result


ROW = {
    "id": "in-1",
    "site": "indeed",
    "job_url": "https://indeed.example.com/viewjob?jk=1",
    "job_url_direct": "https://example-logistics.example.com/jobs/1",
    "title": "Operations Supervisor",
    "company": "Example Logistics",
    "location": "Doha, Qatar",
    "date_posted": date(2026, 12, 20),
    "job_type": "fulltime, contract",
    "interval": "monthly",
    "min_amount": 9000.0,
    "max_amount": 11000.0,
    "currency": "QAR",
    "description": "Lead a team.\n\n\n\nPlan   dispatches.",
}
EMPTY_ROW = {**dict.fromkeys(ROW), "job_url": "https://indeed.example.com/2", "title": "Driver"}


async def ask_jobspy(
    monkeypatch: pytest.MonkeyPatch, result: Any, query: BoardQuery | None = None
) -> Any:
    asked: dict[str, Any] = {}

    def scrape_jobs(**options: Any) -> Any:
        asked.update(options)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(jobspy, "scrape_jobs", scrape_jobs)
    return await JobSpyBoards().search("indeed", query or QUERY), asked


async def test_rows_become_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = {**ROW, "job_url": "javascript:alert(1)", "job_url_direct": None}
    page, asked = await ask_jobspy(monkeypatch, frame([ROW, EMPTY_ROW, broken]))
    assert page.state == "ok"
    [first, second] = page.jobs
    assert first.apply_url == "https://example-logistics.example.com/jobs/1"
    assert first.employment_type == "full_time, contract"
    assert first.salary_text == "QAR 9,000 to 11,000 a month"
    assert first.posted_on == date(2026, 12, 20)
    assert first.description_text == "Lead a team.\n\nPlan dispatches."
    assert (second.company, second.location, second.posted_on, second.salary_text) == (
        "",
        None,
        None,
        None,
    )
    assert asked["country_indeed"].value == "qatar"
    assert (asked["results_wanted"], asked["hours_old"]) == (25, 720)
    assert asked["location"] == "Doha, Qatar"
    assert "proxies" not in asked


@pytest.mark.parametrize(
    ("error", "state"),
    [
        ("response status code 429 (blocked: use a proxy)", "blocked"),
        ("response status code 403 (blocked: use a proxy)", "blocked"),
        ("response status code 500", "failed"),
    ],
)
async def test_errors_and_empty_results_are_different(
    monkeypatch: pytest.MonkeyPatch, error: str, state: str
) -> None:
    page, _ = await ask_jobspy(monkeypatch, frame([]))
    assert page.state == "empty"
    page, _ = await ask_jobspy(monkeypatch, frame([], errors={"indeed": error}))
    assert page.state == state
    page, _ = await ask_jobspy(monkeypatch, RuntimeError(error))
    assert page.state == state


async def test_jobs_found_before_a_block_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    page, _ = await ask_jobspy(monkeypatch, frame([ROW], errors={"indeed": "status code 429"}))
    assert (page.state, len(page.jobs)) == ("blocked", 1)


async def test_the_query_says_how_many_jobs_and_whether_to_read_their_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, asked = await ask_jobspy(monkeypatch, frame([]))
    assert (asked["fetch_description"], asked["results_wanted"]) == (True, 25)
    query = replace(QUERY, read_descriptions=False, results=13)
    _, asked = await ask_jobspy(monkeypatch, frame([]), query=query)
    assert (asked["fetch_description"], asked["results_wanted"]) == (False, 13)


async def test_a_board_can_refuse_only_the_texts(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = {"indeed": ["job 1: response status code 403 (blocked: use a proxy)"]}
    without = {**ROW, "description": None}
    page, _ = await ask_jobspy(monkeypatch, frame([without], warnings=refused))
    assert (page.state, page.refused_texts) == ("ok", True)
    page, _ = await ask_jobspy(monkeypatch, frame([ROW, without], warnings=refused))
    assert not page.refused_texts, "one missing text is not a refusal"


# --- Stage 2 ---


class ScriptedBoards:
    """Answers with a state for each board, or a list of states in order."""

    def __init__(self, **states: Any) -> None:
        self.states = states
        self.asked: list[tuple[str, str]] = []
        self.queries: list[tuple[str, BoardQuery]] = []
        self.active: dict[str, int] = {}

    async def search(self, board: str, query: BoardQuery) -> BoardPage:
        assert self.active.get(board, 0) == 0, "only one request at a time for each board"
        self.active[board] = 1
        await asyncio.sleep(0)
        self.active[board] = 0
        self.asked.append((board, query.title))
        self.queries.append((board, query))
        state = self.states.get(board, "ok")
        if isinstance(state, list):
            state = state.pop(0) if state else "ok"
        number = len(self.asked)
        many = query.results if self.states.get("many") else 1
        jobs = [
            candidate(
                candidate_id=f"{board}-{number}-{n}",
                url=f"https://{board}.example.com/{number}/{n}",
            )
            for n in range(many)
        ]
        warnings = ["job 1: status code 403"] if board in self.states.get("no_texts", ()) else []
        if warnings:
            jobs = [job.model_copy(update={"description_text": ""}) for job in jobs]
        return BoardPage(state, jobs if state == "ok" else [], warnings)


async def run_stage(folder: Path, boards: Any, **options: Any) -> tuple[Context, SourceResults]:
    context = make_context(
        folder, services=Services(boards, FakeWeb(), board_pause=lambda: 4.0), **options
    )
    await plan_searches(context)
    await search_boards(context)
    return context, context.checkpoint.load("search_boards", SourceResults)


async def test_every_board_is_searched_politely(tmp_path: Path) -> None:
    boards = ScriptedBoards()
    context, results = await run_stage(tmp_path, boards)
    assert len(boards.asked) == 30
    assert len(results.jobs) == 30
    assert results.failures == []
    assert context.sleep.__self__.slept == [4.0] * 27  # type: ignore[attr-defined]
    assert context.checkpoint.state.counts.found == 30
    assert not context.checkpoint.state.incomplete


async def test_a_blocked_board_stops_and_the_others_continue(tmp_path: Path) -> None:
    boards = ScriptedBoards(linkedin=["ok", "blocked"])
    context, results = await run_stage(tmp_path, boards)
    asked = [board for board, _ in boards.asked]
    assert (asked.count("linkedin"), asked.count("indeed"), asked.count("bayt")) == (2, 10, 10)
    assert [f.source for f in results.failures] == ["LinkedIn"]
    assert results.stopped == ["linkedin"]
    assert context.checkpoint.state.warnings == ["LinkedIn could not be fully checked."]
    assert context.checkpoint.state.incomplete


async def test_one_failed_search_is_not_the_end_but_two_in_a_row_are(tmp_path: Path) -> None:
    boards = ScriptedBoards(indeed=["failed", "ok", "failed", "failed"], bayt=["failed"])
    _, results = await run_stage(tmp_path, boards)
    asked = [board for board, _ in boards.asked]
    assert (asked.count("indeed"), asked.count("bayt")) == (4, 10)
    assert [f.source for f in results.failures] == ["Indeed"]


async def test_empty_boards_are_not_failures(tmp_path: Path) -> None:
    boards = ScriptedBoards(linkedin="empty", indeed="empty", bayt="empty")
    context, results = await run_stage(tmp_path, boards)
    assert (results.jobs, results.failures) == ([], [])
    assert not context.checkpoint.state.incomplete


async def test_each_board_gives_at_most_150_jobs_from_all_searches(tmp_path: Path) -> None:
    boards = ScriptedBoards(many=True)
    _, results = await run_stage(tmp_path, boards)
    for board in ("linkedin", "indeed", "bayt"):
        assert sum(board in job.source_url for job in results.jobs) == 150
        titles = {title for name, title in boards.asked if name == board}
        assert len(titles) == 10, "no title is left out because the first ones had many jobs"


async def test_a_search_with_few_jobs_leaves_more_for_the_next_ones(tmp_path: Path) -> None:
    boards = ScriptedBoards()  # Each search gives one job.
    await run_stage(tmp_path, boards)
    wanted = [query.results for board, query in boards.queries if board == "indeed"]
    assert wanted == [15, 16, 18, 21, 24, 25, 25, 25, 25, 25]


async def test_the_board_that_showed_a_job_is_remembered(tmp_path: Path) -> None:
    _, results = await run_stage(tmp_path, ScriptedBoards())
    names = {job.canonical_url.split("//")[1].split(".")[0]: shown_by(job) for job in results.jobs}
    assert names == {"linkedin": ["LinkedIn"], "indeed": ["Indeed"], "bayt": ["Bayt"]}


async def test_job_texts_are_read_only_where_the_list_has_none(tmp_path: Path) -> None:
    boards = ScriptedBoards(no_texts=("bayt",))
    await run_stage(tmp_path, boards)
    read = {
        name: [query.read_descriptions for board, query in boards.queries if board == name]
        for name in ("linkedin", "indeed", "bayt")
    }
    assert read["linkedin"] == [True] * 10
    assert read["indeed"] == [False] * 10
    assert read["bayt"] == [True] + [False] * 9, "a refusal is respected"

    boards = ScriptedBoards()
    off = {"sources": {"linkedin_descriptions": False}}
    await run_stage(tmp_path / "2", boards, config=off)
    assert not any(q.read_descriptions for board, q in boards.queries if board == "linkedin")


async def test_all_boards_off_is_allowed(tmp_path: Path) -> None:
    off = {"boards": dict.fromkeys(ALL_ON, False)}
    _, results = await run_stage(tmp_path, ScriptedBoards(), config=off)
    assert (results.jobs, results.searches) == ([], [])


def by_board(results: SourceResults) -> set[str]:
    return {job.source for job in results.jobs}


async def test_sample_boards_return_the_fictional_postings(tmp_path: Path) -> None:
    boards = SampleBoards(SampleData(today=lambda: NOW.date()))
    _, results = await run_stage(tmp_path, boards)
    assert by_board(results) == {"linkedin", "indeed", "bayt"}
    by_title = {job.title: job for job in results.jobs}
    assert by_title["Inventory Control Supervisor"].posted_on == date(2026, 12, 17)
    expected = {p["url"] for p in SampleData().postings if p["source"] in by_board(results)}
    assert {job.source_url for job in results.jobs} == expected
    assert len(results.jobs) == len(expected)

"""Stage 8: more rounds of searching when too few jobs fit (SPEC.md Section 11.11)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError, EngineHealth
from jobhelper.shared.engines.mock import read_json_tag, read_tag
from jobhelper.shared.models import CandidateJob
from jobhelper.worker.checkpoint import Checkpoint
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.check_employers import check_employers
from jobhelper.worker.pipeline.clean_results import clean_results
from jobhelper.worker.pipeline.plan_searches import plan_searches
from jobhelper.worker.pipeline.score_jobs import ScoredResults, score_jobs
from jobhelper.worker.pipeline.search_again import round_totals, search_again
from jobhelper.worker.pipeline.search_boards import search_boards
from jobhelper.worker.pipeline.verify_postings import verify_postings
from jobhelper.worker.pipeline.web_research import web_research
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import BoardPage, BoardQuery
from jobhelper.worker.sources.web import FetchError
from tests.integration.pipeline_tools import FakeWeb, candidate, make_context
from tests.integration.test_score_jobs import points

FIRST = (
    plan_searches,
    search_boards,
    check_employers,
    web_research,
    clean_results,
    verify_postings,
    score_jobs,
)
ONLY_INDEED = {"linkedin": False, "indeed": True, "bayt": False}


@dataclass
class World:
    """Job boards and an AI. Each title finds jobs of its own, with the points given here."""

    first: list[int]  # The points of the jobs that the first title finds.
    more: dict[str, list[int]] = field(default_factory=dict)  # For the titles planned later.
    briefs: list[str] = field(default_factory=list)
    found_by_ai: dict[str, dict[str, Any]] = field(default_factory=dict)  # By words in a brief.
    problems: dict[str, list[Exception]] = field(default_factory=dict)  # One for each question.
    blocked_titles: tuple[str, ...] = ()
    without_text: tuple[str, ...] = ()
    name: str = "mock"
    prompts: list[tuple[str, str]] = field(default_factory=list)
    searched: list[tuple[str, str]] = field(default_factory=list)

    # --- The job board ---

    def points_of(self, title: str) -> list[int]:
        return self.first if title == "First" else self.more.get(title, [])

    async def search(self, board: str, query: BoardQuery) -> BoardPage:
        self.searched.append((board, query.title))
        if query.title in self.blocked_titles:
            return BoardPage("blocked")
        jobs = [self.job(query.title, n) for n in range(len(self.points_of(query.title)))]
        return BoardPage("ok" if jobs else "empty", jobs)

    def job(self, title: str, number: int) -> CandidateJob:
        slug = f"{title.lower().replace(' ', '-')}-{number}"
        no_text = {"description_text": ""} if slug in self.without_text else {}
        return candidate(
            candidate_id=slug,
            url=f"https://indeed.example.com/{slug}",
            title=f"{title} Supervisor",
            company=f"Company {slug}",
            **no_text,
        )

    # --- The AI ---

    async def check(self) -> EngineHealth:
        return EngineHealth(ready=True)

    def asked(self, name: str) -> list[str]:
        return [prompt for task, prompt in self.prompts if task == name]

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.prompts.append((task.name, task.prompt))
        if self.problems.get(task.name):
            raise self.problems[task.name].pop(0)
        match task.name:
            case "plan_searches":
                data: dict[str, Any] = {"searches": [plan("First", "Other name")]}
            case "plan_more":
                # A new title for each round, and one that was already searched.
                done = read_json_tag(task.prompt, "done")
                new = [title for title in self.more if f"{title} in Doha" not in done]
                searches = [plan(title) for title in ("First", *new[:1])]
                data = {"searches": searches, "briefs": self.briefs}
            case "web_research":
                brief = task.prompt.split("match this brief: ")[1].split("\n")[0]
                data = {"jobs": [job for word, job in self.found_by_ai.items() if word in brief]}
            case "score_jobs":
                postings = read_json_tag(task.prompt, "postings")
                data = {"scores": [self.score(posting) for posting in postings]}
            case _:
                raise AssertionError(task.name)
        return AIResult(data=data)

    def score(self, posting: dict[str, Any]) -> dict[str, Any]:
        title, number = posting["title"].removesuffix(" Supervisor"), posting["company"][-1]
        given = 88 if title == "Own page" else self.points_of(title)[int(number)]
        return {"candidate_id": posting["candidate_id"], **points(given, gaps=["No crane licence"])}


def plan(title: str, *others: str) -> dict[str, Any]:
    names = {"title": title, "alternative_titles": list(others), "boards": ["indeed"]}
    return {**names, "city": "Doha", "country": "Qatar"}


def pages(world: World) -> FakeWeb:
    """Indeed refuses automatic visits, as the real one does."""
    refused = FetchError("blocked")
    titles = ("First", "Other name", *world.more)
    return FakeWeb({world.job(t, n).canonical_url: refused for t in titles for n in range(10)})


def start(folder: Path, world: World, web: FakeWeb | None = None, **options: Any) -> Context:
    config = {"boards": ONLY_INDEED, **options.pop("config", {})}
    services = Services(world, web or pages(world), board_pause=lambda: 0)
    return make_context(
        folder, engine=world, services=services, employers=[], config=config, **options
    )


async def find(context: Context) -> list[tuple[str, int]]:
    for stage in (*FIRST, search_again):
        await stage(context)
    return chosen(context.checkpoint)


def chosen(checkpoint: Checkpoint) -> list[tuple[str, int]]:
    jobs = checkpoint.load("score_jobs", ScoredResults).jobs
    return [(found.item.job.candidate_id, found.fit.score) for found in jobs]


async def test_enough_good_jobs_need_no_more_searching(tmp_path: Path) -> None:
    world = World(first=[90, 80, 70, 66, 62, 60, 50])
    context = start(tmp_path, world)
    assert len(await find(context)) == 7
    assert world.asked("plan_more") == []
    assert world.searched == [("indeed", "First")]


async def test_more_rounds_until_enough_good_jobs_are_found(tmp_path: Path) -> None:
    world = World(
        first=[72, 55, 30, 20],
        more={"Second": [81, 64, 41], "Third": [77, 69, 61], "Never": [99]},
    )
    context = start(tmp_path, world)
    assert await find(context) == [
        ("second-0", 81),
        ("third-0", 77),
        ("first-0", 72),
        ("third-1", 69),
        ("second-1", 64),
        ("third-2", 61),
        ("first-1", 55),
    ]
    assert world.searched == [("indeed", "First"), ("indeed", "Second"), ("indeed", "Third")]
    counts = context.checkpoint.state.counts
    assert (counts.found, counts.unique, counts.open, counts.selected) == (10, 10, 0, 7)
    totals = round_totals(context.checkpoint)
    assert totals.removed == {"weak_match": 3}
    assert [s for s in totals.searches if s.endswith("in Doha") and len(s) < 20] == [
        "First in Doha",
        "Second in Doha",
        "Third in Doha",
    ]


async def test_the_ai_learns_from_the_results_and_from_what_was_searched(tmp_path: Path) -> None:
    world = World(first=[72, 30], more={"Second": [80]}, briefs=["Look at Example Ports"])
    await find(start(tmp_path, world))
    first, second = world.asked("plan_more")
    best, worst = read_json_tag(first, "results")
    assert (best["title"], best["points"], best["match"]) == ("First Supervisor", 72, "good")
    assert (worst["points"], worst["match"], worst["missing"]) == (30, "no", ["No crane licence"])
    assert read_json_tag(first, "done")[0] == "First in Doha"
    assert "Second in Doha" in read_json_tag(second, "done")
    assert "Look at Example Ports" in read_json_tag(second, "done")
    assert "Look at Example Ports" in world.asked("web_research")[5]


async def test_nothing_new_ends_the_search(tmp_path: Path) -> None:
    world = World(first=[72, 50], more={"Second": [], "Third": [90]})
    assert await find(start(tmp_path, world)) == [("first-0", 72), ("first-1", 50)]
    assert len(world.asked("plan_more")) == 1


async def test_a_job_is_never_shown_twice(tmp_path: Path) -> None:
    """The second round finds the same opening again, now on the employer's own page."""
    world = World(first=[72], more={"Second": [66]}, briefs=["Look at Company first-0"])
    own = "https://first-0.example.com/jobs/1"
    world.found_by_ai["Look at"] = {
        "url": own,
        "company": "Company first-0",
        "title": "First Supervisor",
        "location": "Doha, Qatar",
    }
    assert await find(start(tmp_path, world)) == [("first-0", 72), ("second-0", 66)]


async def test_an_opening_without_text_is_looked_for_on_another_website(tmp_path: Path) -> None:
    world = World(first=[70, 90], more={"Second": [61]}, without_text=("first-1",))
    own = "https://company-first-1.example.com/jobs/1"
    world.found_by_ai["First Supervisor at Company first-1 in Doha"] = {
        "url": own,
        "company": "Company first-1",
        "title": "First Supervisor",
        "location": "Doha, Qatar",
    }
    web = pages(world)
    web.pages[own] = (
        "<main><h1>First Supervisor</h1><p>Company first-1, Doha, Qatar</p>"
        f"<p>{'You lead a team and plan the work. ' * 12}</p><a href='/apply'>Apply now</a></main>"
    )
    context = start(tmp_path, world, web)
    results = await find(context)
    assert [score for _, score in results] == [90, 70, 61]
    found = context.checkpoint.load("score_jobs", ScoredResults).jobs[0].item
    assert found.posting_url == own
    assert found.job.verification is not None
    assert found.job.verification.state == "confirmed_open"


async def test_a_board_that_refused_is_left_alone(tmp_path: Path) -> None:
    world = World(first=[72], more={"Second": [80], "Third": [90]}, blocked_titles=("Second",))
    world.briefs = ["Look at Example Ports"]
    context = start(tmp_path, world)
    await find(context)
    assert world.searched == [("indeed", "First"), ("indeed", "Second")]
    assert context.checkpoint.state.warnings == [], "the first round searched it completely"
    assert not context.checkpoint.state.incomplete
    assert round_totals(context.checkpoint).failures == []


# --- Limits and problems ---


@pytest.mark.parametrize("problem", ["timeout", "invalid_output"])
async def test_without_a_plan_the_other_names_are_searched(tmp_path: Path, problem: Any) -> None:
    world = World(first=[72], more={"Other name": [70]})
    world.problems["plan_more"] = [EngineError(problem) for _ in range(4)]
    assert await find(start(tmp_path, world)) == [("first-0", 72), ("other-name-0", 70)]


async def test_a_round_that_fails_loses_nothing(tmp_path: Path) -> None:
    world = World(first=[72], more={"Second": [80]})
    context = start(tmp_path, world)
    for stage in FIRST:
        await stage(context)
    world.problems["score_jobs"] = [EngineError("timeout")]
    await search_again(context)
    assert chosen(context.checkpoint) == [("first-0", 72)]
    state = context.checkpoint.state
    assert (state.counts.found, state.counts.unique, state.counts.selected) == (1, 1, 1)
    assert not state.incomplete


@pytest.mark.parametrize(
    ("used", "rounds"),
    [
        ({"ai_calls": 180 - 70 - 7}, 0),  # Seven calls for each resume are kept.
        ({"elapsed_seconds": 110 * 60}, 0),  # Of the 117 minutes for finding jobs.
        ({"ai_calls": 180 - 70 - 8}, 1),
    ],
)
async def test_the_resumes_keep_their_time_and_calls(
    tmp_path: Path, used: dict[str, Any], rounds: int
) -> None:
    world = World(first=[72], more={"Second": [80], "Third": [90]})
    context = start(tmp_path, world)
    for stage in FIRST:
        await stage(context)
    for name, value in used.items():
        setattr(context.checkpoint.state, name, value)
    context.__post_init__()
    await search_again(context)
    assert len(world.asked("plan_more")) == rounds
    assert len(chosen(context.checkpoint)) == 1 + rounds
    assert context.calls_left >= 70
    assert context.checkpoint.state.limit_reached is None
    assert context.ai_allowed


async def test_the_limit_of_a_round_ends_only_that_round(tmp_path: Path) -> None:
    world = World(first=[72], more={"Second": [80, 81, 82, 83, 84, 85, 86, 87, 88]})
    world.briefs = [f"Look at port {n}" for n in range(4)]
    context = start(tmp_path, world)
    for stage in FIRST:
        await stage(context)
    # Each question of the second round fails once, which uses up two calls instead of one.
    for name in ("plan_more", "web_research", "score_jobs"):
        world.problems[name] = [EngineError("rate_limited")]
    context.checkpoint.state.ai_calls = 180 - 70 - 8
    await search_again(context)
    assert context.calls_left >= 70
    assert context.checkpoint.state.limit_reached is None
    assert not context.checkpoint.state.incomplete


@pytest.mark.parametrize("name", ["plan_more", "web_research", "score_jobs"])
async def test_a_pause_in_a_round_continues_there(tmp_path: Path, name: str) -> None:
    world = World(first=[72, 50], more={"Second": [80, 66], "Third": [77, 63, 61]})
    world.briefs = ["Look at Example Ports"]
    context = start(tmp_path, world)
    for stage in FIRST:
        await stage(context)
    before = len(world.searched)
    world.problems[name] = [EngineError("usage_exhausted")]
    with pytest.raises(EngineError, match="usage_exhausted"):
        await search_again(context)
    assert chosen(context.checkpoint) == [("first-0", 72), ("first-1", 50)]

    # The laptop was switched off, so everything comes from the files.
    again = start(tmp_path, world)
    assert again.checkpoint.state.counts.found == context.checkpoint.state.counts.found
    await search_again(again)
    assert [score for _, score in chosen(again.checkpoint)] == [80, 77, 72, 66, 63, 61, 50]
    assert again.checkpoint.state.counts.found == 7
    assert len(world.searched) - before == 2, "no website is asked twice"
    assert len(world.asked("plan_more")) == (3 if name == "plan_more" else 2)


async def test_a_search_that_an_older_version_began_still_finishes(tmp_path: Path) -> None:
    world = World(first=[72], more={"Second": [80]})
    context = start(tmp_path, world)
    for stage in FIRST:
        await stage(context)
    (context.checkpoint.folder / "scores.json").unlink()  # Version 0.10.0 did not write it.
    await search_again(context)
    assert chosen(context.checkpoint) == [("first-0", 72)]
    assert world.asked("plan_more") == []
    assert round_totals(context.checkpoint).searches[0] == "First in Doha"


async def test_dads_words_reach_every_round(tmp_path: Path) -> None:
    world = World(first=[72], more={"Second": [80]})
    world.problems["read_instructions"] = [EngineError("timeout")]
    await find(start(tmp_path, world, instructions="Only day shifts"))
    for name in ("plan_more", "web_research", "score_jobs"):
        assert {read_tag(prompt, "this_search") for prompt in world.asked(name)} == {
            "Only day shifts"
        }

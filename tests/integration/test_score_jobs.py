"""Stages 7 and 8: scores, choices and company notes (SPEC.md Sections 11.7 and 11.8)."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError, EngineHealth
from jobhelper.shared.engines.mock import MockEngine, read_json_tag
from jobhelper.shared.models import CandidateJob, Verification
from jobhelper.worker.context import Context, LimitReachedError
from jobhelper.worker.pipeline.clean_results import CleanJob
from jobhelper.worker.pipeline.research_companies import (
    NOT_FOUND,
    NOT_FOUND_WARNING,
    ResearchResults,
    research_companies,
)
from jobhelper.worker.pipeline.scams import (
    BANK_WARNING,
    CONTACT_WARNING,
    FREE_MAIL_WARNING,
    asks_for_payment,
    scam_warnings,
)
from jobhelper.worker.pipeline.score_jobs import STILL_OPEN, ScoredResults, score_jobs
from jobhelper.worker.pipeline.search_boards import ON_BOARD
from jobhelper.worker.pipeline.verify_postings import VerifiedResults
from jobhelper.worker.services import Services
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from jobhelper.worker.sources.web import FetchError
from tests.integration.pipeline_tools import NOW, FakeWeb, candidate, load, make_context

PARTS = {
    "essential_requirements": 40,
    "relevant_experience": 25,
    "location_and_authorization": 15,
    "seniority": 10,
    "preferences_and_salary": 10,
}


def points(total: int, **changes: Any) -> dict[str, Any]:
    """An AI score whose parts add up to ``total``."""
    parts = {}
    for name, limit in PARTS.items():
        parts[name] = min(total, limit)
        total -= parts[name]
    return {
        **parts,
        "requirements": [],
        "missing_required_qualification": False,
        "reasons": ["You have led a shift team"],
        "gaps": [],
        "check_first": [],
        "scam_signs": [],
        "asks_for_payment": False,
        "against_instructions": False,
        **changes,
    }


class ScoringEngine:
    """Gives each candidate the score from a table. A list is used one answer at a time."""

    name = "mock"

    def __init__(self, scores: dict[str, Any], brief: Any = None) -> None:
        self.scores = scores
        self.brief = brief
        self.groups: list[list[str]] = []
        self.tasks: list[AITask] = []

    async def check(self) -> EngineHealth:
        return EngineHealth(ready=True)

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.tasks.append(task)
        if task.name == "company_brief":
            if isinstance(self.brief, Exception):
                raise self.brief
            return AIResult(data=self.brief)
        names = [p["candidate_id"] for p in read_json_tag(task.prompt, "postings")]
        self.groups.append(names)
        answers = []
        for name in names:
            score = self.scores[name]
            if isinstance(score, list):
                score = score.pop(0)
            if isinstance(score, Exception):
                raise score
            if score is not None:
                answers.append({"candidate_id": name, **score})
        return AIResult(data={"scores": answers})


def job(name: str, state: str = "confirmed_open", **changes: Any) -> CandidateJob:
    """A job of an employer's own page, unless ``board`` says which job board showed it."""
    board = changes.pop("board", None)
    return candidate(
        **{
            "candidate_id": name,
            "flags": [f"{ON_BOARD}{board}"] if board else [],
            "url": f"https://{name}.example.com/jobs/1",
            "company": f"Company {name}",
            "verification": Verification(state=state, checked_at=NOW, evidence="Test"),  # type: ignore[arg-type]
            **changes,
        }
    )


def prepare(folder: Path, engine: Any, jobs: list[CandidateJob], **options: Any) -> Context:
    services = options.pop("services", None) or Services(SampleBoards(SampleData()), FakeWeb())
    context = make_context(folder, engine=engine, services=services, **options)
    items = [CleanJob(job=j, fingerprint="0" * 64) for j in jobs]
    context.checkpoint.save(
        "verify_postings", VerifiedResults, VerifiedResults(jobs=items, removed={})
    )
    return context


async def score(
    folder: Path, table: dict[str, Any], jobs: list[CandidateJob] | None = None, **options: Any
) -> ScoredResults:
    context = prepare(folder, ScoringEngine(table), jobs or [job(n) for n in table], **options)
    await score_jobs(context)
    return context.checkpoint.load("score_jobs", ScoredResults)


def names(results: ScoredResults) -> list[str]:
    return [found.item.job.candidate_id for found in results.jobs]


# --- Scores ---


async def test_code_adds_the_parts_and_chooses_the_label(tmp_path: Path) -> None:
    table = {"a": 100, "b": 75, "c": 74, "d": 60, "e": 59, "f": 45, "g": 44, "h": 0}
    results = await score(tmp_path, {name: points(value) for name, value in table.items()})
    assert [(f.fit.score, f.fit.label) for f in results.jobs] == [
        (100, "strong"),
        (75, "strong"),
        (74, "good"),
        (60, "good"),
        (59, "stretch"),
        (45, "stretch"),
    ]
    assert results.removed == {"weak_match": 2}


async def test_weak_jobs_are_never_used_to_fill_a_batch(tmp_path: Path) -> None:
    table = {f"weak{n}": points(44) for n in range(12)} | {"good": points(80)}
    assert names(await score(tmp_path, table)) == ["good"]


async def test_a_missing_required_licence_caps_the_score(tmp_path: Path) -> None:
    results = await score(tmp_path, {"a": points(95, missing_required_qualification=True)})
    assert (results.jobs, results.removed) == ([], {"missing_requirement": 1})


async def test_scores_outside_the_limits_are_refused(tmp_path: Path) -> None:
    broken = {**points(50), "essential_requirements": 90}
    with pytest.raises(EngineError, match="invalid_output"):
        await score(tmp_path, {"a": broken})


async def test_met_without_proof_must_be_checked(tmp_path: Path) -> None:
    def requirement(name: str, ids: list[str]) -> dict[str, Any]:
        return {"requirement": name, "result": "met", "mandatory": True, "evidence_ids": ids}

    needs = [requirement("Five years of work", ["E1B1"]), requirement("A crane licence", ["X9"])]
    results = await score(tmp_path, {"a": points(80, requirements=needs)})
    assert results.jobs[0].fit.check_first == ["Check that you meet this: A crane licence"]


# --- Choosing ---


async def test_the_batch_size_and_two_jobs_for_each_company(tmp_path: Path) -> None:
    jobs = [job(f"s{n}", company="Same Company LLC") for n in range(3)]
    jobs += [job(f"o{n}") for n in range(6)]
    table = {j.candidate_id: points(90 - n) for n, j in enumerate(jobs)}
    results = await score(tmp_path, table, jobs, preferences={"batch_size": 5})
    assert names(results) == ["s0", "s1", "o0", "o1", "o2"]
    assert results.removed == {"not_in_best": 3, "same_company": 1}


async def test_unverified_jobs_must_be_strong_and_at_most_two(tmp_path: Path) -> None:
    jobs = [job(f"u{n}", "unverified") for n in range(4)] + [job("open")]
    table = {"u0": points(90), "u1": points(75), "u2": points(75), "u3": points(74)}
    results = await score(tmp_path, {**table, "open": points(50)}, jobs)
    assert names(results) == ["u0", "u1", "open"]
    assert results.jobs[0].fit.check_first[0] == STILL_OPEN
    assert results.jobs[2].fit.check_first == []
    assert results.removed == {"unverified": 2}


async def test_a_job_that_a_board_shows_today_follows_the_usual_rules(tmp_path: Path) -> None:
    """LinkedIn and Indeed do not let the program open their pages, so this is most of the jobs."""
    jobs = [job(f"b{n}", "unverified", board="linkedin") for n in range(5)]
    table = {"b0": points(90), "b1": points(75), "b2": points(66), "b3": points(60)}
    results = await score(tmp_path, {**table, "b4": points(44)}, jobs)
    assert names(results) == ["b0", "b1", "b2", "b3"]
    assert all(found.fit.check_first[0] == STILL_OPEN for found in results.jobs)
    assert all(found.item.job.verification.state == "unverified" for found in results.jobs)  # type: ignore[union-attr]
    assert results.removed == {"weak_match": 1}


async def test_an_open_page_wins_when_two_jobs_fit_equally_well(tmp_path: Path) -> None:
    jobs = [job("a", "unverified", board="indeed"), job("b")]
    results = await score(tmp_path, {"a": points(70), "b": points(70)}, jobs)
    assert names(results) == ["b", "a"]


async def test_a_third_good_job_of_a_company_comes_before_a_stretch(tmp_path: Path) -> None:
    jobs = [job(f"s{n}", company="Same Company LLC") for n in range(4)] + [job("far"), job("o")]
    table = {f"s{n}": points(80 - n) for n in range(4)} | {"far": points(50), "o": points(61)}
    results = await score(tmp_path, table, jobs, preferences={"batch_size": 5})
    assert names(results) == ["s0", "s1", "s2", "s3", "o"]
    assert results.removed == {"not_in_best": 1}


# --- Asking the AI ---


async def test_comparing_stops_when_enough_good_jobs_are_found(tmp_path: Path) -> None:
    """The most likely jobs come first, so the rest would only use up Dad's plan."""
    jobs = [job(f"j{n:02}") for n in range(90)]
    table = {j.candidate_id: points(70 if n % 2 else 50) for n, j in enumerate(jobs)}
    engine = ScoringEngine(table)
    context = prepare(tmp_path, engine, jobs, preferences={"batch_size": 10})
    await score_jobs(context)
    assert len(engine.groups) == 6, "15 good ones among the first 30"
    results = context.checkpoint.load("score_jobs", ScoredResults)
    assert [found.fit.label for found in results.jobs] == ["good"] * 10
    assert results.removed == {"not_compared": 60, "not_in_best": 20}
    [warning] = context.checkpoint.state.warnings
    assert warning.startswith("60 less likely jobs were not compared with your resume.")
    assert not context.checkpoint.state.incomplete


async def test_jobs_of_one_company_do_not_end_the_comparing(tmp_path: Path) -> None:
    jobs = [job(f"j{n:02}", company="Same Company LLC") for n in range(40)]
    engine = ScoringEngine({j.candidate_id: points(90) for j in jobs})
    context = prepare(tmp_path, engine, jobs, preferences={"batch_size": 10})
    await score_jobs(context)
    assert len(engine.groups) == 8


async def test_comparing_leaves_time_for_the_resumes(tmp_path: Path) -> None:
    jobs = [job(f"j{n:02}") for n in range(40)]
    engine = ScoringEngine({j.candidate_id: points(50) for j in jobs})
    context = prepare(tmp_path, engine, jobs)
    context.checkpoint.state.elapsed_seconds = 0.65 * 180 * 60
    context.__post_init__()
    await score_jobs(context)
    assert len(engine.groups) == 3
    assert context.checkpoint.state.limit_reached is None


async def test_jobs_are_sent_in_groups_of_five(tmp_path: Path) -> None:
    engine = ScoringEngine({f"j{n}": points(50) for n in range(12)})
    context = prepare(tmp_path, engine, [job(f"j{n}") for n in range(12)])
    await score_jobs(context)
    assert [len(group) for group in engine.groups] == [5, 5, 2]


async def test_a_job_that_the_ai_forgot_is_asked_about_once_more(tmp_path: Path) -> None:
    engine = ScoringEngine({"a": points(80), "b": [None, points(70)], "c": None})
    context = prepare(tmp_path, engine, [job(name) for name in "abc"])
    await score_jobs(context)
    results = context.checkpoint.load("score_jobs", ScoredResults)
    assert names(results) == ["a", "b"]
    assert results.removed == {"not_scored": 1}
    assert engine.groups == [["a", "b", "c"], ["b", "c"]]


async def test_one_bad_group_does_not_lose_the_others(tmp_path: Path) -> None:
    table: dict[str, Any] = {f"j{n}": points(60) for n in range(10)}
    table["j0"] = EngineError("timeout")
    context = prepare(tmp_path, ScoringEngine(table), [job(name) for name in table])
    await score_jobs(context)
    assert len(context.checkpoint.load("score_jobs", ScoredResults).jobs) == 5
    assert context.checkpoint.state.incomplete


async def test_calls_are_kept_for_the_resumes(tmp_path: Path) -> None:
    engine = ScoringEngine({f"j{n:02}": points(50) for n in range(60)})
    jobs = [job(f"j{n:02}") for n in range(60)]
    context = prepare(tmp_path, engine, jobs, preferences={"batch_size": 5})
    context.checkpoint.state.ai_calls = 180 - 35 - 6
    await score_jobs(context)
    assert len(engine.groups) == 6
    assert context.calls_left == 35, "seven for each of the five jobs"
    assert "30 less likely jobs" in context.checkpoint.state.warnings[0]
    assert not context.checkpoint.state.incomplete


async def test_a_small_limit_of_calls_is_shared_with_the_resumes(tmp_path: Path) -> None:
    jobs = [job(f"j{n:02}") for n in range(60)]
    engine = ScoringEngine({j.candidate_id: points(50) for j in jobs})
    limits = {"limits": {"ai_calls": 20}}
    context = prepare(tmp_path, engine, jobs, config=limits, preferences={"batch_size": 15})
    await score_jobs(context)
    assert len(engine.groups) == 10


async def test_the_limit_keeps_scored_jobs_or_reports_nothing_finished(tmp_path: Path) -> None:
    jobs = [job(f"j{n}") for n in range(10)]
    table = {j.candidate_id: points(60) for j in jobs}
    context = prepare(tmp_path, ScoringEngine(table), jobs, config={"limits": {"ai_calls": 1}})
    await score_jobs(context)
    assert len(context.checkpoint.load("score_jobs", ScoredResults).jobs) == 5
    assert context.checkpoint.state.limit_reached == "ai_calls"

    context = prepare(tmp_path / "2", ScoringEngine(table), jobs)
    context.checkpoint.state.ai_calls = 180
    with pytest.raises(LimitReachedError):
        await score_jobs(context)


async def test_no_jobs_is_a_valid_result(tmp_path: Path) -> None:
    engine = ScoringEngine({})
    context = prepare(tmp_path, engine, [])
    await score_jobs(context)
    assert context.checkpoint.load("score_jobs", ScoredResults).jobs == []
    assert engine.tasks == []


# --- Scams ---


@pytest.mark.parametrize(
    "text",
    [
        "A registration fee of QAR 350 must be paid before your application is processed.",
        "Candidates pay the visa fee themselves.",
        "Please transfer a refundable deposit to secure your interview.",
        "Applicants should pay a processing fee.",
    ],
)
def test_requests_for_money_are_found(text: str) -> None:
    assert asks_for_payment(f"Lead a team.\n{text}\nGood pay.")


@pytest.mark.parametrize(
    "text",
    [
        "We never ask candidates to pay a registration fee.",
        "There is no application fee.",
        "Beware of anyone who asks you to pay a fee before the interview.",
        "You will process invoices and pay suppliers.",
        "The company pays your visa.",
        "Collect the deposit from customers before delivery.",
        "Applicants do not pay a visa fee.",
    ],
)
def test_ordinary_text_about_money_is_not_a_request(text: str) -> None:
    assert not asks_for_payment(text)


@pytest.mark.parametrize(
    ("text", "warnings"),
    [
        ("Send your CV to jobs@example-logistics.example.com", []),
        ("Send your CV to hr@el.example.net or jobs@examplelogistics.qa", []),
        ("Send your CV to hiring.example@gmail.com", [FREE_MAIL_WARNING]),
        ("Send your CV to hiring@quick-jobs.test", [CONTACT_WARNING]),
        ("Please send your bank account details with your CV.", [BANK_WARNING]),
        ("We never ask you to send bank details.", []),
        ("Check bank details of new suppliers.", []),
    ],
)
def test_scam_signs_are_found_in_code(text: str, warnings: list[str]) -> None:
    assert scam_warnings(candidate(description_text=text)) == warnings


async def test_payment_drops_a_job_and_other_signs_come_first(tmp_path: Path) -> None:
    jobs = [
        job("code", description_text="Pay the registration fee before the interview."),
        job("ai"),
        job("warned", "unverified", description_text="Write to me@gmail.com"),
        job("suspect"),
    ]
    table = {
        "code": points(90),
        "ai": points(90, asks_for_payment=True),
        "warned": points(80, check_first=["Ask about shifts"], scam_signs=["Something"]),
        "suspect": points(70, check_first=["Ask about pay"], scam_signs=["No such company"]),
    }
    results = await score(tmp_path, table, jobs)
    assert results.removed == {"payment": 2}
    assert results.jobs[0].fit.check_first == [FREE_MAIL_WARNING, STILL_OPEN, "Ask about shifts"]
    assert results.jobs[1].fit.check_first == ["Be careful: No such company", "Ask about pay"]


async def test_a_job_that_goes_against_the_instructions_is_dropped(tmp_path: Path) -> None:
    engine = ScoringEngine({"a": points(90, against_instructions=True), "b": points(70)})
    context = prepare(tmp_path, engine, [job("a"), job("b")], instructions="No night shifts")
    await score_jobs(context)
    results = context.checkpoint.load("score_jobs", ScoredResults)
    assert (names(results), results.removed) == (["b"], {"against_instructions": 1})
    assert "<this_search>No night shifts</this_search>" in engine.tasks[0].prompt


# --- Company notes ---

ABOUT = "https://about.example.com/company"
BRIEF = {
    "company": "It runs warehouses.",
    "position": "You would lead a team.",
    "sources": [
        {"title": "About", "url": ABOUT},
        {"title": "Bad", "url": "https://no.example.com"},
    ],
}


async def research(
    folder: Path, brief: Any, pages: dict[str, Any], jobs: list[CandidateJob], **options: Any
) -> tuple[Context, ScoringEngine, ResearchResults]:
    engine = ScoringEngine({j.candidate_id: points(80) for j in jobs}, brief)
    web = FakeWeb({"https://no.example.com": FetchError("network"), **pages})
    services = Services(SampleBoards(SampleData()), web, company_folder=folder / "companies")
    context = prepare(folder / "batch", engine, jobs, services=services, **options)
    await score_jobs(context)
    await research_companies(context)
    return context, engine, context.checkpoint.load("research_companies", ResearchResults)


async def test_notes_have_sources_that_exist(tmp_path: Path) -> None:
    _, engine, results = await research(tmp_path, BRIEF, {ABOUT: "<p>About</p>"}, [job("a")])
    [notes] = results.notes
    assert notes.company == "It runs warehouses."
    assert [source.url for source in notes.sources] == [ABOUT]
    assert engine.tasks[-1].allow_web


async def test_a_source_that_refuses_visitors_still_exists(tmp_path: Path) -> None:
    pages = {ABOUT: FetchError("blocked")}
    _, _, results = await research(tmp_path, BRIEF, pages, [job("a")])
    assert len(results.notes[0].sources) == 1


async def test_without_a_working_source_the_notes_say_so(tmp_path: Path) -> None:
    context, _, results = await research(tmp_path, BRIEF, {ABOUT: 404}, [job("a")])
    assert results.notes[0].company == NOT_FOUND
    assert results.notes[0].sources == []
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    assert scored.jobs[0].fit.check_first[0] == NOT_FOUND_WARNING


async def test_company_research_is_reused_for_30_days(tmp_path: Path) -> None:
    pages = {ABOUT: "<p>About</p>"}
    jobs = [job("a", company="Same LLC"), job("b", company="Same", title="Other Supervisor")]
    _, engine, results = await research(tmp_path, BRIEF, pages, jobs)
    assert [t.allow_web for t in engine.tasks if t.name == "company_brief"] == [True, False]

    changed = {**BRIEF, "company": "Invented without the web.", "position": "A new position."}
    folder = tmp_path / "companies"
    [saved] = folder.glob("*.json")
    second = [job("c", company="Same")]
    (tmp_path / "later").mkdir()
    folder.rename(tmp_path / "later" / "companies")
    _, engine, results = await research(tmp_path / "later", changed, pages, second)
    assert results.notes[0].company == "It runs warehouses."
    assert results.notes[0].position == "A new position."
    assert not engine.tasks[-1].allow_web

    saved = tmp_path / "later" / "companies" / saved.name
    notes = json.loads(saved.read_text())
    notes["researched_at"] = (NOW - timedelta(days=31)).isoformat()
    saved.write_text(json.dumps(notes))
    (tmp_path / "later" / "batch").rename(tmp_path / "old batch")
    _, engine, _ = await research(tmp_path / "later", changed, pages, second)
    assert engine.tasks[-1].allow_web


async def test_a_failed_note_never_drops_the_job(tmp_path: Path) -> None:
    context, _, results = await research(tmp_path, EngineError("timeout"), {}, [job("a")])
    assert len(results.notes) == 1
    assert len(context.checkpoint.load("score_jobs", ScoredResults).jobs) == 1
    assert context.checkpoint.state.incomplete


@pytest.mark.parametrize("scenario", ["success", "few_jobs"])
async def test_the_mock_selects_the_expected_fictional_jobs(tmp_path: Path, scenario: str) -> None:
    data = SampleData(today=lambda: NOW.date())
    jobs = []
    for posting in data.postings:
        if posting["expected_outcome"].startswith(("selected", "dropped:")):
            jobs.append(
                SampleBoards._candidate(posting).model_copy(
                    update={
                        "verification": Verification(
                            state=posting["expected_state"], checked_at=NOW, evidence="Test"
                        )
                    }
                )
            )
    open_jobs = [j for j in jobs if j.verification and j.verification.state != "closed"]
    engine = MockEngine(scenario)  # type: ignore[arg-type]
    services = Services(SampleBoards(data), SampleWeb(data))
    context = prepare(tmp_path, engine, open_jobs, services=services, employers=load("employers"))
    await score_jobs(context)
    await research_companies(context)
    results = context.checkpoint.load("score_jobs", ScoredResults)
    companies = [found.item.job.company for found in results.jobs]
    if scenario == "few_jobs":
        assert companies == [
            "Example Logistics",
            "Sample Stores",
            "Unclear Freight",
            "Demo Delivery Co",
        ]
        return
    expected = {p["company"] for p in data.postings if p["expected_outcome"] == "selected"}
    assert expected <= set(companies)
    assert "Phantom Shipping" not in companies
    suspicious = next(f for f in results.jobs if f.item.job.company == "Grand Imaginary Holdings")
    assert suspicious.fit.label == "stretch"
    assert suspicious.fit.check_first[:2] == [NOT_FOUND_WARNING, CONTACT_WARNING]

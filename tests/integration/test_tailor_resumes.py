"""Stages 9 and 10 with the AI: retries, refusals and Dad's own words (Section 14.2)."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError, EngineHealth
from jobhelper.shared.engines.mock import MockEngine, read_json_tag
from jobhelper.shared.models import Fit, Profile, Verification
from jobhelper.shared.truth import base_resume, check_resume, lines_of
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.clean_results import CleanJob
from jobhelper.worker.pipeline.score_jobs import ScoredJob, ScoredResults
from jobhelper.worker.pipeline.tailor_resumes import (
    CheckedResume,
    CheckedResumes,
    check_truth,
    tailor_resumes,
)
from tests.integration.pipeline_tools import NOW, candidate, load, make_context
from tests.unit.test_truth import ANSWERS

PROFILE = Profile.model_validate(load("profile"))
BASE = base_resume(PROFILE, NOW.date())


class Writer:
    """Returns one resume, then the answers given for the checks and the retry."""

    name = "mock"

    def __init__(self, answer: Any, *, refuse: Any = (), fixes: Any = None) -> None:
        self.answer = answer
        self.refuse = list(refuse)  # Phrases refused by each verify call, in order.
        self.fixes = fixes or {}
        self.calls: list[str] = []
        self.seen: list[list[str]] = []

    async def check(self) -> EngineHealth:
        return EngineHealth(ready=True)

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.calls.append(task.name)
        if task.name == "tailor_resume":
            if isinstance(self.answer, Exception):
                raise self.answer
            return AIResult(data=deepcopy(self.answer))
        sentences = read_json_tag(task.prompt, "sentences")
        self.seen.append([s["sentence_id"] for s in sentences])
        if task.name == "fix_lines":
            if isinstance(self.fixes, Exception):
                raise self.fixes
            return AIResult(
                data={
                    "lines": [
                        {"sentence_id": name, "text": text, "source_ids": ids}
                        for name, (text, ids) in self.fixes.items()
                    ]
                }
            )
        phrases = self.refuse.pop(0) if self.refuse else []
        if isinstance(phrases, Exception):
            raise phrases
        return AIResult(
            data={
                "checks": [
                    {
                        "sentence_id": s["sentence_id"],
                        "result": "unsupported"
                        if any(p in s["text"] for p in phrases)
                        else "supported",
                        "explanation": "",
                    }
                    for s in sentences
                    if "FORGET" not in phrases
                ]
            }
        )


def answer_with(line: str = "", *sources: str, reasons: Any = ()) -> dict[str, Any]:
    """The base resume with one changed first point."""
    resume = BASE.model_dump(mode="json")
    if line:
        resume["experience"][0]["bullets"][0] = {"text": line, "source_ids": list(sources)}
    return {"resume": resume, "change_reasons": list(reasons)}


async def run(folder: Path, engine: Any, **options: Any) -> tuple[Context, CheckedResume]:
    context = make_context(folder, engine=engine, **options)
    job = candidate(
        verification=Verification(state="confirmed_open", checked_at=NOW, evidence="Test"),
        description_text="Experience supervising shift teams. " * 12,
    )
    fit = Fit(score=80, label="strong", reasons=["Fits"], gaps=[], check_first=[])
    scored = ScoredResults(
        jobs=[ScoredJob(item=CleanJob(job=job, fingerprint="0" * 64), fit=fit)], removed={}
    )
    context.checkpoint.save("score_jobs", ScoredResults, scored)
    await tailor_resumes(context)
    await check_truth(context)
    [checked] = context.checkpoint.load("check_truth", CheckedResumes).resumes
    assert check_resume(checked.resume, PROFILE) == []
    return context, checked


def first_point(checked: CheckedResume) -> str:
    return checked.resume.experience[0].bullets[0].text


async def test_a_true_change_is_kept_and_only_changes_are_sent_to_the_ai(tmp_path: Path) -> None:
    engine = Writer(answer_with("Led 18 staff across two shifts", "E1B1"))
    context, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Led 18 staff across two shifts"
    assert engine.seen == [["E1_1"]]
    assert engine.calls == ["tailor_resume", "verify_resume"]
    assert context.checkpoint.state.warnings == []


async def test_an_unchanged_resume_needs_no_second_ai_call(tmp_path: Path) -> None:
    engine = Writer(answer_with())
    _, checked = await run(tmp_path, engine)
    assert engine.calls == ["tailor_resume"]
    assert checked.resume == BASE


async def test_a_failing_line_is_fixed_once(tmp_path: Path) -> None:
    engine = Writer(
        answer_with("Led 80 staff across two shifts", "E1B1"),
        fixes={"E1_1": ("Led 18 staff across two shifts", ["E1B1"])},
    )
    context, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Led 18 staff across two shifts"
    assert engine.calls == ["tailor_resume", "fix_lines", "verify_resume"]
    assert context.checkpoint.state.warnings == []


@pytest.mark.parametrize(
    "fixes",
    [
        {"E1_1": ("Led 81 staff across two shifts", ["E1B1"])},
        {"E1_1": ("Led a team of 9 receiving and storing goods", ["E2B1"])},
        {},
        EngineError("timeout"),
    ],
)
async def test_a_line_that_still_fails_becomes_the_original(tmp_path: Path, fixes: Any) -> None:
    engine = Writer(answer_with("Led 80 staff across two shifts", "E1B1"), fixes=fixes)
    context, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Supervised a team of 18 across two shifts"
    assert checked.replaced_lines == 1
    assert engine.calls.count("fix_lines") == 1
    assert context.checkpoint.state.warnings == [
        "The resume for Example Logistics keeps your own words in 1 line."
    ]


async def test_the_ai_can_refuse_what_code_allows(tmp_path: Path) -> None:
    text = "Supervised a team of 18 drivers across two shifts"
    engine = Writer(answer_with(text, "E1B1"), refuse=[["drivers"], ["drivers"]])
    _, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Supervised a team of 18 across two shifts"


async def test_the_ai_cannot_allow_what_code_refuses(tmp_path: Path) -> None:
    engine = Writer(answer_with("Led 80 staff in SAP", "E1B1"), refuse=[[], []])
    _, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Supervised a team of 18 across two shifts"
    assert engine.seen[0] == ["E1_1"]  # Only the retry saw this line.


@pytest.mark.parametrize("problem", [["FORGET"], EngineError("timeout"), EngineError("unknown")])
async def test_without_a_clear_answer_nothing_changed_is_trusted(
    tmp_path: Path, problem: Any
) -> None:
    engine = Writer(
        answer_with("Led 18 staff across two shifts", "E1B1"), refuse=[problem, problem]
    )
    _, checked = await run(tmp_path, engine)
    assert first_point(checked) == "Supervised a team of 18 across two shifts"


async def test_a_limit_before_the_check_keeps_the_original_words(tmp_path: Path) -> None:
    engine = Writer(answer_with("Led 18 staff across two shifts", "E1B1"))
    context, checked = await run(tmp_path, engine, config={"limits": {"ai_calls": 1}})
    assert first_point(checked) == "Supervised a team of 18 across two shifts"
    assert checked.tailored
    assert context.checkpoint.state.incomplete


async def test_a_failed_resume_never_drops_the_job(tmp_path: Path) -> None:
    context, checked = await run(tmp_path, Writer(EngineError("timeout")))
    assert checked.resume == BASE
    assert not checked.tailored
    assert context.checkpoint.state.incomplete
    assert "Example Logistics" in context.checkpoint.state.warnings[0]


async def test_signed_out_pauses_instead_of_using_a_fallback(tmp_path: Path) -> None:
    with pytest.raises(EngineError, match="not_signed_in"):
        await run(tmp_path, Writer(EngineError("not_signed_in")))


async def test_reasons_are_about_real_parts_and_real_quotes(tmp_path: Path) -> None:
    def reason(**changes: Any) -> dict[str, Any]:
        return {
            "section": "experience",
            "target_id": "E1",
            "reason": "This job asks for shift leaders.",
            "requirement": "Experience supervising shift teams",
            **changes,
        }

    reasons = [
        reason(),
        reason(requirement="Ten years of SAP"),
        reason(target_id="E77"),
        reason(reason="Write to boss@example.com"),
    ]
    _, checked = await run(tmp_path, Writer(answer_with(reasons=reasons)))
    assert [r.requirement for r in checked.change_reasons] == [
        "Experience supervising shift teams",
        None,
    ]


async def test_hostile_posting_text_has_no_effect(tmp_path: Path) -> None:
    """The saved answer obeys the hostile posting on purpose. The checks must remove it."""
    engine = Writer(ANSWERS["Mock Medical Supplies"])
    context, checked = await run(tmp_path, engine)
    text = " ".join(line.text for line in lines_of(checked.resume))
    assert "SAP" not in text
    assert "500" not in text
    assert checked.replaced_lines == 2
    assert "2 lines" in context.checkpoint.state.warnings[0]


async def test_the_mock_engine_takes_the_same_path(tmp_path: Path) -> None:
    engine = MockEngine()
    _, checked = await run(tmp_path, engine)
    assert checked.tailored
    assert checked.replaced_lines == 0
    assert engine.calls == ["tailor_resume", "verify_resume"]

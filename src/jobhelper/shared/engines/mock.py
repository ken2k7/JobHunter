"""A pretend AI that answers from fixtures/engine without internet (SPEC.md Section 12.2)."""

from __future__ import annotations

import asyncio
import html
import json
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Literal, get_args

from jobhelper.shared.answers import InstructionsAnswer
from jobhelper.shared.engines.base import (
    AIResult,
    AITask,
    CancelToken,
    ChatEvent,
    ChatRequest,
    EngineError,
    EngineHealth,
)
from jobhelper.shared.paths import resource_folder

Scenario = Literal[
    "success",
    "few_jobs",
    "slow",
    "invalid_output",
    "rate_limited",
    "not_signed_in",
    "partial",
]
SCENARIOS: tuple[str, ...] = get_args(Scenario)


def _fold(text: str) -> str:
    return re.sub(r"\W+", " ", text.casefold()).strip()


def read_tag(prompt: str, tag: str) -> str:
    # Data blocks start a line. The safety rules also mention tag names, but inside a sentence.
    match = re.search(rf"^<{tag}>(.*?)</{tag}>", prompt, re.DOTALL | re.MULTILINE)
    if match is None:
        raise EngineError("unknown", f"the prompt has no {tag} block")
    return match[1]


def read_json_tag(prompt: str, tag: str) -> Any:
    return json.loads(read_tag(prompt, tag))


class MockEngine:
    """Picks saved answers by task name and by the job or person named in the input."""

    name = "mock"

    def __init__(
        self,
        scenario: Scenario = "success",
        folder: Path | None = None,
        delay_seconds: float | None = None,
    ) -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"Unknown scenario. Choose one of: {', '.join(SCENARIOS)}")
        self.scenario: Scenario = scenario
        self.folder = folder or resource_folder("fixtures") / "engine"
        self.delay_seconds = (
            delay_seconds if delay_seconds is not None else (2.0 if scenario == "slow" else 0.0)
        )
        self.calls: list[str] = []
        self._composed: dict[str, Callable[[str], dict[str, Any]]] = {
            "read_instructions": self._read_instructions,
            "score_jobs": self._score_jobs,
            "tailor_resume": self._tailor_resume,
            "verify_resume": self._verify_resume,
            "fix_lines": self._fix_lines,
        }

    async def check(self) -> EngineHealth:
        if self.scenario == "not_signed_in":
            return EngineHealth(ready=False, code="not_signed_in", detail="Mock scenario")
        return EngineHealth(ready=True, detail="Sample answers")

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.calls.append(task.name)
        cancel.raise_if_cancelled()
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        self._maybe_fail(task)
        if self.scenario == "invalid_output":
            data: dict[str, Any] = {"unexpected": "This does not match any schema"}
        elif task.name in self._composed:
            data = self._composed[task.name](task.prompt)
        else:
            data = self._saved(task.name, task.prompt)
        return AIResult(data=data, model="mock", input_tokens=0, output_tokens=0, search_count=0)

    def _maybe_fail(self, task: AITask) -> None:
        if self.scenario == "rate_limited":
            raise EngineError("rate_limited", "Mock scenario")
        if self.scenario == "not_signed_in":
            raise EngineError("not_signed_in", "Mock scenario")
        if self.scenario == "partial":
            slow_jobs = self._load("tailor_resume")["times_out_when_partial"]
            if task.name == "web_research" or (
                task.name == "tailor_resume"
                and read_json_tag(task.prompt, "posting")["company"] in slow_jobs
            ):
                raise EngineError("timeout", "Mock scenario")

    def _load(self, task: str) -> dict[str, Any]:
        path = self.folder / f"{task}.json"
        try:
            loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise EngineError("unknown", f"no saved answer for {task}") from None
        return loaded

    def _saved(self, task: str, text: str) -> dict[str, Any]:
        """The first saved answer whose words all appear in the input, else the default."""
        data = self._load(task)
        words = _fold(html.unescape(text))
        for item in data["saved"]:
            if all(_fold(phrase) in words for phrase in item["match"]):
                answer: dict[str, Any] = item["answer"]
                return answer
        default: dict[str, Any] = data["default"]
        return default

    @staticmethod
    def _read_instructions(prompt: str) -> dict[str, Any]:
        """Dad's saved preferences, because the sample jobs only fit those."""
        saved = read_json_tag(prompt, "preferences")
        return {name: saved[name] for name in InstructionsAnswer.model_fields}

    def _score_jobs(self, prompt: str) -> dict[str, Any]:
        good_jobs = self._load("score_jobs")["kept_when_few_jobs"]
        scores = []
        for posting in read_json_tag(prompt, "postings"):
            score = dict(self._saved("score_jobs", f"{posting['company']} {posting['title']}"))
            if self.scenario == "few_jobs" and posting["company"] not in good_jobs:
                score.update(essential_requirements=5, relevant_experience=5)
            scores.append({**score, "candidate_id": posting["candidate_id"]})
        return {"scores": scores}

    def _tailor_resume(self, prompt: str) -> dict[str, Any]:
        posting = read_json_tag(prompt, "posting")
        answer = self._saved("tailor_resume", f"{posting['company']} {posting['title']}")
        return answer or self._unchanged_resume(read_json_tag(prompt, "profile"))

    @staticmethod
    def _unchanged_resume(profile: dict[str, Any]) -> dict[str, Any]:
        def cited(facts: list[dict[str, str]], limit: int) -> list[dict[str, Any]]:
            return [{"text": f["text"], "source_ids": [f["id"]]} for f in facts[:limit]]

        first_id = next(
            (item["id"] for key in ("summary_facts", "experience") for item in profile[key]), "S1"
        )
        return {
            "resume": {
                "headline": {"text": profile["headline"], "source_ids": [first_id]},
                "summary": cited(profile["summary_facts"], 3),
                "experience": [
                    {"experience_id": job["id"], "bullets": cited(job["bullets"], 3)}
                    for job in profile["experience"]
                ],
                "skill_ids": [s["id"] for s in profile["skills"]],
                "education_ids": [e["id"] for e in profile["education"]],
                "certification_ids": [c["id"] for c in profile["certifications"]],
                "language_ids": [item["id"] for item in profile["languages"]],
            },
            "change_reasons": [],
        }

    def _verify_resume(self, prompt: str) -> dict[str, Any]:
        doubtful = [_fold(p) for p in self._load("verify_resume")["unsupported_phrases"]]
        checks = []
        for sentence in read_json_tag(prompt, "sentences"):
            bad = any(phrase in _fold(sentence["text"]) for phrase in doubtful)
            checks.append(
                {
                    "sentence_id": sentence["sentence_id"],
                    "result": "unsupported" if bad else "supported",
                    "explanation": "The profile does not say this." if bad else "",
                }
            )
        return {"checks": checks}

    @staticmethod
    def _fix_lines(prompt: str) -> dict[str, Any]:
        """Repeats the same lines, so the fallback to Dad's own words is always exercised."""
        lines = read_json_tag(prompt, "sentences")
        keys = ("sentence_id", "text", "source_ids")
        return {"lines": [{key: line[key] for key in keys} for line in lines]}


class MockChatEngine:
    """Streams a saved chat reply in small pieces."""

    name = "mock"

    def __init__(
        self,
        scenario: Scenario = "success",
        folder: Path | None = None,
        delay_seconds: float = 0.03,
    ) -> None:
        self.scenario: Scenario = scenario
        self.folder = folder or resource_folder("fixtures") / "engine"
        self.delay_seconds = 0.4 if scenario == "slow" else delay_seconds
        self.requests: list[ChatRequest] = []

    async def stream(self, request: ChatRequest, cancel: CancelToken) -> AsyncIterator[ChatEvent]:
        self.requests.append(request)
        if self.scenario == "rate_limited":
            raise EngineError("rate_limited", "Mock scenario")
        if self.scenario == "not_signed_in":
            raise EngineError("not_signed_in", "Mock scenario")
        saved = json.loads((self.folder / "chat.json").read_text(encoding="utf-8"))
        question = _fold(request.turns[-1].text) if request.turns else ""
        reply = next(
            (i["answer"] for i in saved["saved"] if any(_fold(m) in question for m in i["match"])),
            saved["default"],
        )
        for piece in re.findall(r"\S+\s*", reply):
            cancel.raise_if_cancelled()
            await asyncio.sleep(self.delay_seconds)
            yield ChatEvent(kind="text", text=piece)
        yield ChatEvent(kind="done", model="mock", input_tokens=0, output_tokens=0)

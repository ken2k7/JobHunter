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
            "verify_letter": self._verify_resume,
            "write_letter": self._write_letter,
            "change_letter": self._change_letter,
            "change_resume": self._change_resume,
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
        """Saved changes fit only Sam's resume. Everybody else keeps theirs as it is."""
        posting = read_json_tag(prompt, "posting")
        answer = self._saved("tailor_resume", f"{posting['company']} {posting['title']}")
        names = {
            line.get("line_id", line.get("skill_id"))
            for part in read_json_tag(prompt, "resume")
            for line in part["lines"]
        }
        named = {line["line_id"] for line in answer["lines"]}
        named |= {name for order in answer["order"] for name in order["first"]}
        return answer if named <= names else {"lines": [], "order": []}

    @staticmethod
    def _write_letter(prompt: str) -> dict[str, Any]:
        """A letter from the first facts of the profile, so it works for everybody."""
        profile, posting = read_json_tag(prompt, "profile"), read_json_tag(prompt, "posting")

        def said(fact: dict[str, str]) -> dict[str, Any]:
            text = fact["text"].rstrip(".")
            return {"text": f"I {text[0].lower()}{text[1:]}.", "source_ids": [fact["id"]]}

        points = [point for job in profile["experience"] for point in job["bullets"]]
        middle = [said(fact) for fact in points[:3]]
        opening = f"I am writing to apply for the position of {posting['job']}."
        closing = "I would welcome the chance to talk with you about this position."
        return {
            "letter": {
                "greeting": "Dear Hiring Manager,",
                "paragraphs": [
                    [{"text": opening, "source_ids": ["JOB"]}],
                    middle,
                    [{"text": closing, "source_ids": ["JOB"]}],
                ],
            }
        }

    @staticmethod
    def _change_letter(prompt: str) -> dict[str, Any]:
        """Adds one polite sentence, or a sentence with what Dad has said about himself."""
        letter = read_json_tag(prompt, "letter")
        wish = html.unescape(read_tag(prompt, "wish"))
        told = re.search(r"\bthat (I (?:can|speak|have|am)\b[^.!?]*)", wish)
        if told:
            new = {"text": f"{told[1][0].upper()}{told[1][1:]}.", "source_ids": ["HIM"]}
        else:
            new = {"text": "Thank you for reading my application.", "source_ids": ["JOB"]}
        letter["paragraphs"][-1].insert(0, new)
        return {"letter": letter, "not_done": ""}

    @staticmethod
    def _change_resume(prompt: str) -> dict[str, Any]:
        """Understands a few plain wishes, enough to try everything with the sample jobs."""
        parts = read_json_tag(prompt, "resume")
        wish = html.unescape(read_tag(prompt, "wish"))
        answer: dict[str, Any] = {
            "lines": [], "order": [], "added": [], "removed": [], "not_done": "",
        }  # fmt: skip
        words = set(_fold(wish).split())
        lines = [
            (part["list_id"], line)
            for part in parts
            if part["list_id"] not in ("headline", "skills")
            for line in part["lines"]
        ]
        best = max(
            lines, key=lambda item: len(words & set(_fold(item[1]["text"]).split())), default=None
        )
        added = re.search(r"\badd that (I [^.!?\n]*)", wish)
        if added:
            place = next((p["list_id"] for p in parts if p["list_id"][0] == "E"), "summary")
            text = re.sub(r"^I (?:also )?", "", added[1])
            answer["added"] = [
                {
                    "place": place,
                    "text": f"{text[0].upper()}{text[1:]}",
                    "source_ids": ["HIS_WORDS"],
                    "why": "You asked to add this.",
                    "his_words": added[1],
                }
            ]
        elif best and words & {"remove", "delete"}:
            answer["removed"] = [{"line_id": best[1]["line_id"], "his_words": wish}]
        elif best and words & {"first", "top", "up"}:
            answer["order"] = [
                {
                    "list_id": best[0],
                    "first": [best[1]["line_id"]],
                    "why": "You asked for this line to come first.",
                    "requirement": None,
                }
            ]
        else:
            answer["not_done"] = "This is a sample, so it understands only a few wishes."
        return answer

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


def _order(asked: str) -> str:
    """Plain wishes for a change get an order, like from the real chat."""
    if not re.search(r"\b(?:add that|remove|delete|put|move|cover letter)\b", asked, re.IGNORECASE):
        return ""
    if not re.search(r"\bletter\b", asked, re.IGNORECASE):
        return f"I will change that in your resume. <change_resume>{asked}</change_resume>"
    is_new = re.search(r"\bwrite\b.*\bletter\b", asked, re.IGNORECASE)
    order = "Write a cover letter" if is_new else asked
    return f"I will do that for you. <change_letter>{order}</change_letter>"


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
        asked = request.turns[-1].text if request.turns else ""
        question = _fold(asked)
        reply = next(
            (i["answer"] for i in saved["saved"] if any(_fold(m) in question for m in i["match"])),
            _order(asked) or saved["default"],
        )
        for piece in re.findall(r"\S+\s*", reply):
            cancel.raise_if_cancelled()
            await asyncio.sleep(self.delay_seconds)
            yield ChatEvent(kind="text", text=piece)
        yield ChatEvent(kind="done", model="mock", input_tokens=0, output_tokens=0)

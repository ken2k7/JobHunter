"""Builds a pipeline context for stage tests, without the runner or the internet."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jobhelper.shared.config import WorkerConfig, load_worker_config
from jobhelper.shared.engines.base import CancelToken
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.exchange import build_request
from jobhelper.shared.models import BatchPayload, CandidateJob
from jobhelper.worker.checkpoint import Checkpoint
from jobhelper.worker.context import Context
from jobhelper.worker.sources.web import Page

ROOT = Path(__file__).resolve().parents[2]
PERSON = ROOT / "fixtures" / "sample_person"
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
REQUEST_ID = "7c1b5b3e-6a53-4b4e-9a5c-0f1b0a3f2d11"


def load(name: str) -> Any:
    return json.loads((PERSON / f"{name}.json").read_text(encoding="utf-8"))


class FakeTime:
    def __init__(self) -> None:
        self.now = NOW
        self.slept: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return (self.now - NOW).total_seconds()

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)
        await asyncio.sleep(0)


def make_context(
    folder: Path,
    *,
    services: Any = None,
    engine: Any = None,
    preferences: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    employers: list[Any] | None = None,
    known_jobs: list[Any] | None = None,
    config: dict[str, Any] | None = None,
    instructions: str = "",
) -> Context:
    payload = BatchPayload.model_validate(
        {
            "profile": profile or load("profile"),
            "preferences": {**load("preferences"), **(preferences or {})},
            "employers": load("employers") if employers is None else employers,
            "known_jobs": known_jobs or [],
            "instructions": instructions,
        }
    )
    request = build_request(REQUEST_ID, "batch", payload, None, NOW)
    fake_time = FakeTime()
    settings: WorkerConfig = load_worker_config(folder / "no-settings.toml", config)
    return Context(
        request=request,
        config=settings,
        engine=engine or MockEngine(),
        checkpoint=Checkpoint.open(folder / "work", request, NOW),
        cancel=CancelToken(),
        clock=fake_time,
        monotonic=fake_time.monotonic,
        sleep=fake_time.sleep,
        services=services,
    )


def candidate(**changes: Any) -> CandidateJob:
    url = changes.pop("url", "https://example-logistics.example.com/careers/jobs/4101")
    return CandidateJob.model_validate(
        {
            "candidate_id": "test-1",
            "source": "indeed",
            "source_url": url,
            "canonical_url": url,
            "company": "Example Logistics",
            "title": "Operations Supervisor",
            "location": "Doha, Qatar",
            "posted_on": "2026-12-20",
            "employment_type": "full_time",
            "description_text": "Lead a shift team. " * 30,
            **changes,
        }
    )


class FakeWeb:
    """Answers from a table. A missing address is a 404, and errors can be put in the table."""

    def __init__(self, pages: dict[str, Any] | None = None, rendered: Any = None) -> None:
        self.pages = pages or {}
        self.rendered = rendered or {}
        self.asked: list[str] = []
        self.sent: list[dict[str, Any]] = []

    def _answer(self, table: dict[str, Any], url: str) -> Page:
        answer = table.get(url, 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Page):
            return answer
        if isinstance(answer, int):
            return Page(url, url, answer, "<h1>No page</h1>")
        if isinstance(answer, str):
            return Page(url, url, 200, answer)
        return Page(url, url, 200, json.dumps(answer), "application/json")

    async def get(self, url: str) -> Page:
        self.asked.append(url)
        return self._answer(self.pages, url)

    async def post_json(self, url: str, body: dict[str, Any]) -> Page:
        self.sent.append(body)
        return await self.get(url)

    async def render(self, url: str) -> Page:
        self.asked.append(f"browser {url}")
        return self._answer(self.rendered, url)


def saved(name: str) -> Any:
    """A saved answer from a career system."""
    text = (ROOT / "fixtures" / "ats" / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text

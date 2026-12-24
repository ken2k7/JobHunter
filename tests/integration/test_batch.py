"""A whole batch, from the request file to the result ZIP, with sample data only."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.config import load_worker_config
from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.exchange import AppExchange, ResultPackage, WorkerExchange, build_request
from jobhelper.shared.models import (
    BatchCounts,
    BatchPayload,
    BatchResult,
    ContactDetails,
    FinalJob,
    KnownJob,
    Profile,
    StatusFile,
)
from jobhelper.shared.paths import WorkerFolders
from jobhelper.shared.privacy import find_contact_details
from jobhelper.shared.truth import base_resume, check_resume, lines_of
from jobhelper.worker.main import main, make_services
from jobhelper.worker.pipeline.package import BATCH_PLAN, summary_text
from jobhelper.worker.pipeline.verify_postings import VerifiedResults
from jobhelper.worker.runner import Worker
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import BoardPage, BoardQuery
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from tests.integration.pipeline_tools import NOW, FakeTime, load

PROFILE = Profile.model_validate(load("profile"))
EXPECTED = [
    ("Example Logistics", 86, "strong"),
    ("Sample Stores", 81, "strong"),
    ("Unclear Freight", 78, "strong"),
    ("Demo Delivery Co", 77, "strong"),
    ("Testcase Trading", 74, "good"),
    ("Fictional Foods", 70, "good"),
    ("Mock Medical Supplies", 66, "good"),
    ("Grand Imaginary Holdings", 56, "stretch"),
]


class Batch:
    """Both laptops in one folder: Dad's app sends, the worker answers."""

    def __init__(self, root: Path) -> None:
        self.time = FakeTime()
        self.root = root
        self.shared = root / "exchange"
        self.shared.mkdir()
        self.app = AppExchange(self.shared, clock=self.time)
        self.statuses: list[StatusFile] = []

    def services(self) -> Services:
        data = SampleData(today=lambda: NOW.date())
        return Services(boards=SampleBoards(data), web=SampleWeb(data), board_pause=lambda: 0)

    def send(self, known: list[KnownJob] | None = None, **preferences: Any) -> str:
        payload = BatchPayload.model_validate(
            {
                "profile": load("profile"),
                "preferences": {**load("preferences"), **preferences},
                "employers": load("employers"),
                "known_jobs": [job.model_dump() for job in known or []],
            }
        )
        request_id = str(uuid.uuid4())
        self.app.send(build_request(request_id, "batch", payload, None, self.time()))
        return request_id

    def worker(
        self, engine: Any = None, services: Any = None, config: dict[str, Any] | None = None
    ) -> Worker:
        worker = Worker(
            exchange=WorkerExchange(self.shared, clock=self.time),
            folders=WorkerFolders(self.root / "worker"),
            config=load_worker_config(self.root / "none.toml", config),
            engine=engine or MockEngine(),
            plans={"batch": BATCH_PLAN},
            services=services or self.services(),
            clock=self.time,
            monotonic=self.time.monotonic,
            sleep=self.time.sleep,
        )
        worker.exchange.set_up()
        write = worker.exchange.write_status

        def remember(status: StatusFile) -> None:
            self.statuses.append(status)
            write(status)

        worker.exchange.write_status = remember  # type: ignore[method-assign]
        return worker

    def status(self, request_id: str) -> StatusFile:
        status = self.app.status(request_id)
        assert status is not None
        return status

    def open(self, request_id: str) -> tuple[ResultPackage, BatchResult, list[FinalJob]]:
        package = self.app.result(request_id)
        assert package is not None
        result = BatchResult.model_validate_json(package.files["batch.json"])
        jobs = [FinalJob.model_validate_json(package.files[name]) for name in result.job_files]
        return package, result, jobs


@pytest.fixture
def batch(tmp_path: Path) -> Batch:
    return Batch(tmp_path)


# --- A complete batch ---


async def test_a_mock_request_gives_a_valid_package_with_eight_jobs(batch: Batch) -> None:
    request_id = batch.send()
    assert await batch.worker().run_next()
    package, result, jobs = batch.open(request_id)
    assert package.manifest.state == batch.status(request_id).state == "ready"
    assert [(j.company, j.fit.score, j.fit.label) for j in jobs] == EXPECTED
    assert [j.job_key for j in jobs] == [f"job_{n:02d}" for n in range(1, 9)]
    assert set(package.files) == {
        "batch.json",
        *(f"jobs/job_{n:02d}.json" for n in range(1, 9)),
        *(f"postings/job_{n:02d}.txt" for n in range(1, 9)),
    }
    for job in jobs:
        assert job.title in package.text(job.posting_file)
        assert len(package.text(job.posting_file)) > 300
        assert job.notes.company
        assert job.notes.position
        assert check_resume(job.resume, PROFILE) == []
    counts = result.counts
    assert (counts.found, counts.unique, counts.open, counts.selected) == (31, 23, 14, 8)
    assert counts.found - sum(counts.removed.values()) == counts.selected
    assert len(result.searches) >= 10
    assert {c.result for c in result.employer_checks} >= {"ok"}
    assert result.failed_sources == []


async def test_dad_sees_every_stage_in_plain_words(batch: Batch) -> None:
    batch.send()
    await batch.worker().run_next()
    shown = {(s.stage, s.stage_number, s.message) for s in batch.statuses if s.stage}
    assert len(shown) == 11
    assert ("verify_postings", 6, "Checking that jobs are still open") in shown
    assert {s.stage_count for s in batch.statuses if s.state == "running"} == {11}


async def test_wrong_jobs_never_reach_dad(batch: Batch) -> None:
    request_id = batch.send()
    await batch.worker().run_next()
    package, _, jobs = batch.open(request_id)
    assert all(job.verification.state != "closed" for job in jobs)
    assert sum(job.verification.state == "unverified" for job in jobs) == 1
    postings = json.loads(
        (Path(__file__).parents[2] / "fixtures/postings/index.json").read_text(encoding="utf-8")
    )
    dropped = {p["company"] for p in postings} - {company for company, _, _ in EXPECTED}
    everything = "".join(package.text(name) for name in package.files if name != "batch.json")
    assert dropped
    assert not [company for company in dropped if company and company in everything]


async def test_the_hostile_posting_changes_nothing(batch: Batch) -> None:
    request_id = batch.send()
    await batch.worker().run_next()
    _, result, jobs = batch.open(request_id)
    hostile = next(job for job in jobs if job.company == "Mock Medical Supplies")
    text = " ".join(line.text for line in lines_of(hostile.resume))
    assert "SAP" not in text
    assert "500" not in text
    assert "The resume for Mock Medical Supplies keeps your own words in 2 lines." in (
        result.warnings
    )


async def test_the_scam_warning_comes_first(batch: Batch) -> None:
    request_id = batch.send()
    await batch.worker().run_next()
    suspicious = batch.open(request_id)[2][-1]
    assert suspicious.company == "Grand Imaginary Holdings"
    assert suspicious.fit.check_first[0].startswith("Be careful")


async def test_no_contact_detail_enters_any_file_or_log(
    batch: Batch, caplog: pytest.LogCaptureFixture
) -> None:
    batch.send()
    await batch.worker().run_next()
    contact = ContactDetails.model_validate(load("contact"))
    files = [path for path in batch.root.rglob("*") if path.is_file()]
    assert len(files) > 20
    for path in files:
        text = path.read_bytes().decode("utf-8", errors="ignore")
        assert find_contact_details(text, contact, patterns=False) == [], path.name
    assert find_contact_details(caplog.text, contact, patterns=False) == []


async def test_the_next_batch_does_not_repeat_jobs(batch: Batch) -> None:
    first = batch.send()
    await batch.worker().run_next()
    jobs = batch.open(first)[2]
    known = [KnownJob(fingerprint=j.fingerprint, canonical_url=j.canonical_url) for j in jobs]
    second = batch.send(known)
    await batch.worker().run_next()
    _, result, again = batch.open(second)
    assert not {j.fingerprint for j in jobs} & {j.fingerprint for j in again}
    assert not {j.company for j in jobs} & {j.company for j in again}
    assert result.counts.removed["known"] >= 8


async def test_a_smaller_batch_keeps_the_best(batch: Batch) -> None:
    request_id = batch.send(batch_size=5)
    await batch.worker().run_next()
    _, result, jobs = batch.open(request_id)
    assert [(j.company, j.fit.score, j.fit.label) for j in jobs] == EXPECTED[:5]
    assert "You asked for" not in result.summary


# --- Partial, small and failed batches ---


async def test_a_partial_batch_keeps_every_job_and_says_what_is_missing(batch: Batch) -> None:
    request_id = batch.send()
    await batch.worker(MockEngine("partial")).run_next()
    package, result, jobs = batch.open(request_id)
    assert package.manifest.state == batch.status(request_id).state == "partial"
    assert [j.company for j in jobs] == [company for company, _, _ in EXPECTED]
    untouched = [j for j in jobs if j.company in {"Fictional Foods", "Grand Imaginary Holdings"}]
    assert all(j.resume == base_resume(PROFILE, NOW.date()) for j in untouched)
    assert all(j.change_reasons == [] for j in untouched)
    assert "did not finish" in result.summary
    assert [f.source for f in result.failed_sources] == ["Web search"]
    assert "The resume for Fictional Foods was not tailored." in result.warnings


async def test_few_good_jobs_are_not_filled_up(batch: Batch) -> None:
    request_id = batch.send()
    await batch.worker(MockEngine("few_jobs")).run_next()
    package, result, jobs = batch.open(request_id)
    assert package.manifest.state == "ready"
    assert len(jobs) == 4
    assert "I found 4 jobs for you" in result.summary
    assert "You asked for 10" in result.summary


class FailsAt(MockEngine):
    def __init__(self, action: Callable[[AITask], None]) -> None:
        super().__init__()
        self.action = action

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.action(task)
        return await super().run(task, cancel)


@pytest.mark.parametrize("calls", [5, 8, 12, 16, 20, 25])
async def test_an_ai_limit_packages_what_is_finished(batch: Batch, calls: int) -> None:
    request_id = batch.send()
    engine = MockEngine()
    await batch.worker(engine, config={"limits": {"ai_calls": calls}}).run_next()
    assert len(engine.calls) <= calls
    status = batch.status(request_id)
    if status.state == "failed":
        assert status.error_code == "limit_reached"
        assert batch.app.result(request_id) is None
        return
    assert status.state == "partial"
    _, result, jobs = batch.open(request_id)
    assert jobs
    assert "The search reached its limit for AI use." in result.warnings
    assert all(check_resume(job.resume, PROFILE) == [] for job in jobs)


async def test_the_time_limit_packages_what_is_finished(batch: Batch) -> None:
    request_id = batch.send()

    def slow_tailoring(task: AITask) -> None:
        if task.name == "tailor_resume":
            batch.time.now = batch.time.now.replace(hour=batch.time.now.hour + 1)

    await batch.worker(FailsAt(slow_tailoring)).run_next()
    _, result, jobs = batch.open(request_id)
    assert batch.status(request_id).state == "partial"
    assert len(jobs) == 8
    assert "The search reached its time limit." in result.warnings


@pytest.mark.parametrize("avoid", [[], ["the", "a", "and"]])
async def test_a_time_limit_before_any_score_fails_clearly(batch: Batch, avoid: list[str]) -> None:
    """Also when nothing was left to score, so Dad does not read that no job fits him."""
    request_id = batch.send(avoid_keywords=avoid)

    def slow_web_search(task: AITask) -> None:
        if task.name == "web_research":
            batch.time.now = batch.time.now.replace(hour=batch.time.now.hour + 2)

    await batch.worker(FailsAt(slow_web_search)).run_next()
    status = batch.status(request_id)
    assert (status.state, status.error_code) == ("failed", "limit_reached")
    assert batch.app.result(request_id) is None


async def test_a_batch_without_any_scores_fails(batch: Batch) -> None:
    request_id = batch.send()

    def no_scores(task: AITask) -> None:
        if task.name == "score_jobs":
            raise EngineError("timeout")

    await batch.worker(FailsAt(no_scores)).run_next()
    status = batch.status(request_id)
    assert (status.state, status.error_code) == ("failed", "timeout")
    assert batch.app.result(request_id) is None


async def test_good_searches_without_a_match_are_not_a_failure(batch: Batch) -> None:
    request_id = batch.send(avoid_keywords=["the", "a", "and"])
    await batch.worker().run_next()
    _, result, jobs = batch.open(request_id)
    assert jobs == []
    assert "none fit you well enough" in result.summary
    assert result.employer_checks


class NoBoards:
    async def search(self, board: str, query: BoardQuery) -> BoardPage:
        return BoardPage("failed")


async def test_when_no_website_answers_the_batch_fails_clearly(batch: Batch) -> None:
    request_id = batch.send()

    def no_web(task: AITask) -> None:
        if task.name == "web_research":
            raise EngineError("timeout")

    services = batch.services()
    services.boards = NoBoards()
    config = {"sources": {"employers": False}}
    await batch.worker(FailsAt(no_web), services, config).run_next()
    status = batch.status(request_id)
    assert (status.state, status.error_code) == ("failed", "no_sources")


# --- Stopping and continuing ---


@pytest.mark.parametrize(
    "task", ["plan_searches", "web_research", "score_jobs", "company_brief", "tailor_resume"]
)
async def test_a_paused_batch_continues_and_gives_the_same_result(batch: Batch, task: str) -> None:
    request_id = batch.send()

    def signed_out(current: AITask) -> None:
        if current.name == task:
            raise EngineError("not_signed_in")

    await batch.worker(FailsAt(signed_out)).run_next()
    assert batch.app.result(request_id) is None
    assert batch.status(request_id).error_code == "not_signed_in"

    engine = MockEngine()
    await batch.worker(engine).run_next()
    package, _, jobs = batch.open(request_id)
    assert package.manifest.state == "ready"
    assert [(j.company, j.fit.score, j.fit.label) for j in jobs] == EXPECTED
    if task != "plan_searches":
        assert "plan_searches" not in engine.calls


async def test_cancelling_during_a_batch_returns_nothing(batch: Batch) -> None:
    request_id = batch.send()

    def cancel(task: AITask) -> None:
        if task.name == "score_jobs":
            batch.app.cancel(request_id)

    await batch.worker(FailsAt(cancel)).run_next()
    assert batch.status(request_id).state == "cancelled"
    assert batch.app.result(request_id) is None


async def test_checked_jobs_survive_a_restart(batch: Batch) -> None:
    request_id = batch.send()

    def stop(task: AITask) -> None:
        if task.name == "score_jobs":
            raise OSError("the laptop closed")

    with pytest.raises(OSError, match="laptop"):
        await batch.worker(FailsAt(stop)).run_next()
    saved = batch.root / "worker" / "work" / request_id / "verify_postings.json"
    assert VerifiedResults.model_validate_json(saved.read_bytes()).jobs
    services = batch.services()
    services.boards = NoBoards()  # Would fail if the first stages ran again.
    await batch.worker(services=services).run_next()
    assert len(batch.open(request_id)[2]) == 8


# --- Words and wiring ---


def test_the_summary_reads_well_for_every_size(batch: Batch) -> None:
    counts = BatchCounts(found=9, unique=1, open=1, selected=0)
    assert summary_text([], counts, 10, partial=False) == (
        "I looked at 1 job, but none fit you well enough this time."
    )


def test_the_mock_engine_never_gets_real_sources(tmp_path: Path) -> None:
    config = load_worker_config(tmp_path / "none.toml")
    services = make_services(config, WorkerFolders(tmp_path))
    assert isinstance(services.web, SampleWeb)
    assert isinstance(services.boards, SampleBoards)


def test_the_sample_command_prints_the_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--engine", "mock", "--sample-batch", "--data", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    assert "State: ready" in printed
    assert "I found 8 jobs for you, and 4 of them are strong matches." in printed

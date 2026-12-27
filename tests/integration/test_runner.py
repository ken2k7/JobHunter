from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.answers import CompanyBriefAnswer
from jobhelper.shared.config import ConfigError, WorkerConfig, load_worker_config
from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError, EngineHealth
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.exchange import AppExchange, WorkerExchange, build_request
from jobhelper.shared.models import (
    BatchPayload,
    EmployerListPayload,
    EmployerListResult,
    ProfilePayload,
    ProfileResult,
)
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker import checkpoint
from jobhelper.worker.context import Context, LimitReachedError
from jobhelper.worker.main import main
from jobhelper.worker.pipeline.simple_requests import EMPLOYER_PLAN, PROFILE_PLAN
from jobhelper.worker.runner import NothingFinishedError, Plan, Stage, Worker

PERSON = Path(__file__).resolve().parents[2] / "fixtures" / "sample_person"
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
GOOD = {"company": "A", "position": "B", "sources": []}


class Clock:
    """Time that moves only when a test moves it."""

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


class ScriptedEngine:
    """Returns or raises the next item each time it is called."""

    name = "scripted"

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.calls = 0

    async def check(self) -> EngineHealth:
        return EngineHealth(ready=True)

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.calls += 1
        item = self.script.pop(0) if self.script else GOOD
        if isinstance(item, Exception):
            raise item
        return AIResult(data=item)


def load(name: str) -> Any:
    return json.loads((PERSON / f"{name}.json").read_text(encoding="utf-8"))


class Setup:
    def __init__(self, root: Path) -> None:
        self.clock = Clock()
        self.folders = WorkerFolders(root / "worker")
        self.shared = root / "exchange"
        self.shared.mkdir()
        self.app = AppExchange(self.shared, clock=self.clock)
        self.ran: list[str] = []

    def worker(
        self, stages: list[Stage] | None = None, engine: Any = None, **config: Any
    ) -> Worker:
        plan = Plan(stages or [self.stage("one")], lambda _: {"batch.json": b"{}"})
        worker = Worker(
            exchange=WorkerExchange(self.shared, clock=self.clock),
            folders=self.folders,
            config=WorkerConfig.model_validate(config),
            engine=engine or MockEngine(),
            plans={"batch": plan, "profile": PROFILE_PLAN, "employer_list": EMPLOYER_PLAN},
            clock=self.clock,
            monotonic=self.clock.monotonic,
            sleep=self.clock.sleep,
        )
        worker.exchange.set_up()
        return worker

    def stage(self, name: str, action: Callable[[Context], Awaitable[None]] | None = None) -> Stage:
        async def run(context: Context) -> None:
            self.ran.append(name)
            if action:
                await action(context)

        return Stage(name, f"Doing {name}", run)

    def send_batch(self) -> str:
        payload = BatchPayload(
            profile=load("profile"),
            preferences=load("preferences"),
            employers=load("employers"),
            known_jobs=[],
        )
        return self.send("batch", payload)

    def send(self, kind: Any, payload: Any) -> str:
        request_id = str(uuid.uuid4())
        self.app.send(build_request(request_id, kind, payload, None, self.clock()))
        return request_id

    def state(self, request_id: str) -> str | None:
        status = self.app.status(request_id)
        return status.state if status else None


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


async def ask(context: Context, about: str = "x") -> CompanyBriefAnswer:
    return await context.ask("company_brief", CompanyBriefAnswer, posting={"company": about})


async def test_a_batch_runs_every_stage_once_and_returns_a_result(setup: Setup) -> None:
    request_id = setup.send_batch()
    worker = setup.worker([setup.stage("one"), setup.stage("two")])
    assert await worker.run_next()
    assert setup.ran == ["one", "two"]
    status = setup.app.status(request_id)
    assert status is not None
    assert status.state == "ready"
    package = setup.app.result(request_id)
    assert package is not None
    assert package.files == {"batch.json": b"{}"}
    assert not await worker.run_next()
    assert setup.ran == ["one", "two"]


async def test_progress_names_the_stage(setup: Setup) -> None:
    request_id = setup.send_batch()
    seen: list[Any] = []

    async def look(context: Context) -> None:
        context.count(found=12, unique=7)
        seen.append(setup.app.status(request_id))

    await setup.worker([setup.stage("one"), setup.stage("two", look)]).run_next()
    [status] = seen
    assert (status.state, status.stage, status.stage_number, status.stage_count) == (
        "running",
        "two",
        2,
        2,
    )
    assert status.message == "Doing two"
    assert (status.counts.found, status.counts.unique) == (12, 7)


async def test_a_stopped_batch_resumes_at_the_right_stage(setup: Setup) -> None:
    request_id = setup.send_batch()
    engine = ScriptedEngine()

    async def save(context: Context) -> None:
        context.checkpoint.save("found", list[str], ["job"])
        context.count(found=1)

    async def laptop_closes(context: Context) -> None:
        await ask(context)
        setup.clock.now += timedelta(minutes=5)
        raise KeyboardInterrupt

    stages = [setup.stage("one", save), setup.stage("two", laptop_closes), setup.stage("three")]
    with pytest.raises(KeyboardInterrupt):
        await setup.worker(stages, engine).run_next()
    assert setup.state(request_id) == "running"
    assert setup.ran == ["one", "two"]

    async def continue_work(context: Context) -> None:
        assert context.checkpoint.load("found", list[str]) == ["job"]
        assert context.checkpoint.state.counts.found == 1
        await ask(context)

    setup.clock.now += timedelta(hours=8)
    stages = [setup.stage("one"), setup.stage("two", continue_work), setup.stage("three")]
    await setup.worker(stages, engine).run_next()
    assert setup.ran == ["one", "two", "two", "three"]
    assert setup.state(request_id) == "ready"
    assert engine.calls == 1, "the saved AI answer is used again"


async def test_a_search_goes_on_after_an_update_that_saves_stages_in_another_form(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = ScriptedEngine()

    async def first(context: Context) -> None:
        await ask(context)
        context.checkpoint.save("one", CompanyBriefAnswer, CompanyBriefAnswer(**GOOD))

    async def second(context: Context) -> None:
        context.checkpoint.load("one", CompanyBriefAnswer)
        if len(setup.ran) == 2:
            raise KeyboardInterrupt  # The update closes the program here.

    stages = [setup.stage("one", first), setup.stage("two", second)]
    request_id = setup.send_batch()
    monkeypatch.setattr(checkpoint, "__version__", "0.0.1")
    with pytest.raises(KeyboardInterrupt):
        await setup.worker(stages, engine).run_next()
    assert setup.ran == ["one", "two"]

    monkeypatch.undo()
    [saved] = setup.folders.root.rglob("one.json")
    saved.write_text('{"company": "A", "old_field": 1}', encoding="utf-8")
    worker = setup.worker(stages, engine)
    await worker.run_next()
    assert setup.state(request_id) != "failed"
    await worker.run_next()
    assert setup.ran == ["one", "two", "two", "one", "two"]
    assert setup.state(request_id) == "ready"
    assert engine.calls == 1, "the answers of the AI are used again"


async def test_a_damaged_stage_of_this_version_does_not_start_again_and_again(
    setup: Setup,
) -> None:
    async def load_it(context: Context) -> None:
        context.checkpoint.folder.joinpath("one.json").write_text("{}", encoding="utf-8")
        context.checkpoint.load("one", CompanyBriefAnswer)

    request_id = setup.send_batch()
    await setup.worker([setup.stage("one", load_it)]).run_next()
    assert setup.ran == ["one"]
    assert setup.state(request_id) == "failed"


async def test_time_while_the_laptop_was_off_does_not_count(setup: Setup) -> None:
    setup.send_batch()

    async def work_then_fail(context: Context) -> None:
        setup.clock.now += timedelta(minutes=50)
        context.save()
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        await setup.worker([setup.stage("one", work_then_fail)]).run_next()
    setup.clock.now += timedelta(hours=10)
    left: list[float] = []

    async def look(context: Context) -> None:
        left.append(context.seconds_left)

    await setup.worker([setup.stage("one", look)]).run_next()
    assert left == [130 * 60]


async def test_changed_request_does_not_reuse_old_work(setup: Setup) -> None:
    request_id = setup.send_batch()
    folder = setup.folders.work / request_id
    folder.mkdir(parents=True)
    (folder / "state.json").write_text("{damaged")
    await setup.worker().run_next()
    assert setup.state(request_id) == "ready"


async def test_cancel_before_the_start(setup: Setup) -> None:
    request_id = setup.send_batch()
    setup.app.cancel(request_id)
    await setup.worker().run_next()
    assert setup.ran == []
    assert setup.state(request_id) == "cancelled"


async def test_cancel_between_stages_keeps_the_checkpoint(setup: Setup) -> None:
    request_id = setup.send_batch()

    async def press_cancel(_: Context) -> None:
        setup.app.cancel(request_id)

    await setup.worker([setup.stage("one", press_cancel), setup.stage("two")]).run_next()
    assert setup.ran == ["one"]
    assert setup.state(request_id) == "cancelled"
    assert (setup.folders.work / request_id / "state.json").exists()
    assert setup.app.result(request_id) is None


async def test_cancel_before_an_ai_call(setup: Setup) -> None:
    request_id = setup.send_batch()
    engine = ScriptedEngine()

    async def cancel_then_ask(context: Context) -> None:
        setup.app.cancel(request_id)
        await ask(context)

    await setup.worker([setup.stage("one", cancel_then_ask)], engine).run_next()
    assert engine.calls == 0
    assert setup.state(request_id) == "cancelled"


async def test_ai_call_limit_counts_retries_and_keeps_finished_work(setup: Setup) -> None:
    request_id = setup.send_batch()
    engine = ScriptedEngine({"wrong": 1}, GOOD, GOOD, GOOD)

    async def ask_many(context: Context) -> None:
        try:
            for number in range(10):
                await ask(context, str(number))
        except LimitReachedError as error:
            context.limit_reached(error)

    worker = setup.worker([setup.stage("one", ask_many)], engine, limits={"ai_calls": 3})
    await worker.run_next()
    assert engine.calls == 3
    status = setup.app.status(request_id)
    assert status is not None
    assert status.state == "partial"
    assert status.warnings == ["The search reached its limit for AI use."]


async def test_time_limit_without_results_fails_clearly(setup: Setup) -> None:
    request_id = setup.send_batch()

    async def too_slow(context: Context) -> None:
        setup.clock.now += timedelta(minutes=181)
        await ask(context)

    await setup.worker([setup.stage("one", too_slow)]).run_next()
    status = setup.app.status(request_id)
    assert status is not None
    assert (status.state, status.error_code) == ("failed", "limit_reached")


@pytest.mark.parametrize("code", ["not_signed_in", "usage_exhausted", "not_installed"])
async def test_engine_problems_pause_the_worker_and_keep_the_request(
    setup: Setup, code: Any
) -> None:
    request_id = setup.send_batch()
    engine = ScriptedEngine(EngineError(code))

    async def ask_once(context: Context) -> None:
        await ask(context)

    worker = setup.worker([setup.stage("one"), setup.stage("two", ask_once)], engine)
    await worker.run_next()
    status = setup.app.status(request_id)
    assert status is not None
    assert (status.state, status.error_code) == ("accepted", code)
    assert worker.pause is not None
    assert not await worker.run_next(), "nothing runs while paused"
    await worker.beat()
    beat = setup.app.heartbeat()
    assert beat is not None
    assert (beat.state, beat.engine_ready) == ("paused", False)

    worker.resume()
    await worker.run_next()
    assert setup.ran == ["one", "two", "two"]
    assert setup.state(request_id) == "ready"


async def test_a_pause_ends_at_the_time_the_provider_gave(setup: Setup) -> None:
    setup.send_batch()
    engine = ScriptedEngine(EngineError("usage_exhausted", retry_at=NOW + timedelta(hours=2)))

    async def ask_once(context: Context) -> None:
        await ask(context)

    worker = setup.worker([setup.stage("one", ask_once)], engine)
    await worker.run_next()
    setup.clock.now = NOW + timedelta(minutes=119)
    assert not await worker.run_next()
    setup.clock.now = NOW + timedelta(hours=2)
    assert await worker.run_next()


async def test_rate_limits_wait_longer_each_time_then_pause(setup: Setup) -> None:
    request_id = setup.send_batch()
    engine = ScriptedEngine(*[EngineError("rate_limited")] * 4)

    async def ask_once(context: Context) -> None:
        await ask(context)

    worker = setup.worker([setup.stage("one", ask_once)], engine)
    await worker.run_next()
    assert setup.clock.slept == [30, 60, 120]
    assert worker.pause is not None
    assert setup.state(request_id) == "accepted"


async def test_unexpected_problems_fail_the_request_but_not_the_worker(setup: Setup) -> None:
    first = setup.send_batch()
    setup.clock.now += timedelta(seconds=1)
    second = setup.send_batch()

    async def fail_first(context: Context) -> None:
        if context.request.request_id == first:
            raise RuntimeError("a mistake in the code")

    worker = setup.worker([setup.stage("one", fail_first)])
    assert await worker.run_next()
    assert await worker.run_next()
    assert [setup.state(first), setup.state(second)] == ["failed", "ready"]


async def test_a_stage_can_end_a_request_with_a_clear_message(setup: Setup) -> None:
    request_id = setup.send_batch()

    async def nothing(_: Context) -> None:
        raise NothingFinishedError("no_jobs", "No good matches this time.")

    await setup.worker([setup.stage("one", nothing)]).run_next()
    status = setup.app.status(request_id)
    assert status is not None
    assert (status.state, status.message) == ("failed", "No good matches this time.")


async def test_only_two_batches_run_each_day(setup: Setup) -> None:
    ids = []
    for _ in range(3):
        ids.append(setup.send_batch())
        setup.clock.now += timedelta(seconds=1)
    worker = setup.worker()
    while await worker.run_next():
        pass
    assert [setup.state(i) for i in ids] == ["ready", "ready", "failed"]
    status = setup.app.status(ids[2])
    assert status is not None
    assert status.error_code == "daily_limit"
    setup.clock.now += timedelta(days=1)
    tomorrow = setup.send_batch()
    await worker.run_next()
    assert setup.state(tomorrow) == "ready"


async def test_new_work_waits_when_the_helper_pauses_it(setup: Setup) -> None:
    request_id = setup.send_batch()
    worker = setup.worker()
    worker.accepting = False
    assert not await worker.run_next()
    worker.accepting = True
    assert await worker.run_next()
    assert setup.state(request_id) == "ready"


async def test_the_app_can_ask_for_the_result_again(setup: Setup) -> None:
    request_id = setup.send_batch()
    worker = setup.worker()
    await worker.run_next()
    path = setup.shared / "results" / f"{request_id}.zip"
    path.write_bytes(b"damaged")
    setup.app.acknowledge(request_id, "repackage")
    assert await worker.run_next()
    assert setup.app.result(request_id) is not None
    assert setup.ran == ["one"], "the search does not run again"
    assert not await worker.run_next(), "one request for a new copy is answered once"


async def test_checkpoints_are_deleted_fourteen_days_after_the_acknowledgement(
    setup: Setup,
) -> None:
    done, cancelled = setup.send_batch(), setup.send_batch()
    setup.app.cancel(cancelled)
    worker = setup.worker()
    while await worker.run_next():
        pass
    setup.app.acknowledge(done)
    keep = setup.folders.work / "notes from the helper"
    keep.mkdir()
    setup.clock.now += timedelta(days=13)
    worker.clean_up()
    assert (setup.folders.work / done).exists()
    setup.clock.now += timedelta(days=1)
    worker.clean_up()
    assert not (setup.folders.work / done).exists()
    assert keep.exists()


async def test_profile_request_returns_a_draft(setup: Setup) -> None:
    request_id = setup.send("profile", ProfilePayload(resume_text="Supervised a team of 18"))
    await setup.worker().run_next()
    package = setup.app.result(request_id)
    assert package is not None
    result = ProfileResult.model_validate_json(package.files["profile.json"])
    assert result.profile.experience[0].employer == "Example Freight Co"
    assert result.questions_for_review


async def test_invented_contact_details_in_a_draft_are_refused(setup: Setup) -> None:
    request_id = setup.send("profile", ProfilePayload(resume_text="Supervised a team"))
    profile = load("profile")
    profile["headline"] = "Supervisor, call +974 4400 0000"
    engine = ScriptedEngine({"profile": profile, "questions_for_review": []})
    await setup.worker(engine=engine).run_next()
    status = setup.app.status(request_id)
    assert status is not None
    assert status.error_code == "contact_details_returned"


async def test_employer_request_skips_known_names_and_bad_links(setup: Setup) -> None:
    payload = EmployerListPayload(
        profile=load("profile"),
        preferences=load("preferences"),
        known_employers=["example LOGISTICS"],
    )
    request_id = setup.send("employer_list", payload)
    found = {"name": "New Co", "website": "not a link", "careers_url": None, "country": None}
    answer = {
        "employers": [
            {**found, "why": "Runs a warehouse"},
            {**found, "name": "new co.", "why": "The same company"},
            {**found, "name": "Example Logistics", "why": "Already known"},
        ]
    }
    await setup.worker(engine=ScriptedEngine(answer)).run_next()
    package = setup.app.result(request_id)
    assert package is not None
    [employer] = EmployerListResult.model_validate_json(package.files["employers.json"]).employers
    assert (employer.name, employer.website, employer.source) == ("New Co", None, "ai")


def test_settings_merge_and_mistakes_are_named(tmp_path: Path) -> None:
    file = tmp_path / "config.toml"
    assert load_worker_config(file).engine.name == "mock"
    file.write_text("[limits]\nai_calls = 10\n[boards]\nbayt = false\n")
    config = load_worker_config(file, {"engine": {"scenario": "few_jobs"}})
    assert (config.limits.ai_calls, config.limits.batch_minutes) == (10, 180)
    assert (config.boards["linkedin"], config.boards["bayt"]) == (True, False)
    assert config.engine.scenario == "few_jobs"
    file.write_text("[limits]\nai_calls = 0\n")
    with pytest.raises(ConfigError, match=r"limits\.ai_calls"):
        load_worker_config(file)
    file.write_text("not toml")
    with pytest.raises(ConfigError, match="cannot be read"):
        load_worker_config(file)


def test_the_program_answers_waiting_requests_and_stops(setup: Setup, tmp_path: Path) -> None:
    request_id = setup.send("profile", ProfilePayload(resume_text="Supervised a team"))
    arguments = ["--engine", "mock", "--exchange", str(setup.shared), "--once"]
    assert main([*arguments, "--data", str(tmp_path / "data")]) == 0
    assert setup.app.result(request_id) is not None
    assert setup.app.heartbeat() is not None


def test_a_missing_shared_folder_is_explained(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--exchange", str(tmp_path / "gone"), "--once", "--data", str(tmp_path / "data")]
    assert main(arguments) == 2
    assert "shared folder cannot be found" in capsys.readouterr().err

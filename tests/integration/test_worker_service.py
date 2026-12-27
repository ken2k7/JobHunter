"""The worker in its own thread: pause, cancel, retry, start, settings and quit."""

from __future__ import annotations

import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.config import ConfigError, load_worker_config
from jobhelper.shared.engines.base import EngineError, EngineHealth
from jobhelper.shared.models import utc_now
from jobhelper.worker import build
from jobhelper.worker.service import WorkerService
from tests.integration.worker_tools import Bench, FakeEngine, until


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def test_the_snapshot_follows_a_request(bench: Bench) -> None:
    bench.warnings = ["Bayt did not answer."]
    request_id = bench.send()
    with bench.service() as service:
        until(lambda: (service.snapshot["running"] or {}).get("stage_number") == 2)
        now = service.snapshot
        running = now["running"]
        assert (now["state"], running["id"]) == ("running", request_id)
        assert running["stage"] == "Checking that jobs are still open"
        assert (running["stage_number"], running["stage_count"]) == (2, 2)
        assert running["warnings"] == ["Bayt did not answer."]
        assert now["last_success"] is None
        assert now["waiting"] == []
        bench.go_on.set()
        until(lambda: service.snapshot["state"] == "idle")
        until(lambda: service.snapshot["last_success"])
        assert service.snapshot["last_success"]["engine"] == "Codex"
        assert bench.state(request_id) == "ready"


def test_pausing_keeps_the_running_request_and_stops_the_next(bench: Bench) -> None:
    first = bench.send()
    with bench.service() as service:
        until(lambda: service.is_working)
        service.pause(True)
        assert "No new request starts" in service.snapshot["text"]
        second = bench.send()
        bench.go_on.set()
        until(lambda: bench.state(first) == "ready")
        until(lambda: service.snapshot["state"] == "paused")
        until(lambda: [item["id"] for item in service.snapshot["waiting"]] == [second])
        until(lambda: (beat := bench.app.heartbeat()) is not None and beat.state == "paused")
        assert bench.state(second) is None
        service.pause(False)
        until(lambda: bench.state(second) == "ready")


def test_cancelling_keeps_the_checkpoint(bench: Bench) -> None:
    request_id = bench.send()
    with bench.service() as service:
        until(lambda: len(bench.ran) == 2)
        service.cancel("another request")
        assert service.is_working
        service.cancel(request_id)
        until(lambda: bench.state(request_id) == "cancelled")
        until(lambda: service.snapshot["state"] == "idle")
        assert bench.checkpoint(request_id)["completed"] == ["first"]
        assert bench.checkpoint(request_id)["finished"] == "cancelled"


def test_a_waiting_request_can_be_cancelled_too(bench: Bench) -> None:
    request_id = bench.send()
    with bench.service(automatic=False) as service:
        until(lambda: service.snapshot["waiting"])
        service.cancel(request_id)
        until(lambda: bench.state(request_id) == "cancelled")
        assert bench.ran == []


def test_retry_goes_on_from_the_checkpoint(bench: Bench) -> None:
    retry_at = utc_now() + timedelta(hours=2)
    bench.failure = EngineError("usage_exhausted", retry_at=retry_at)
    bench.go_on.set()
    request_id = bench.send()
    with bench.service() as service:
        until(lambda: service.snapshot["can_retry"])
        now = service.snapshot
        assert now["state"] == "problem"
        assert "paused and saved" in now["text"]
        assert now["engine"]["retry_at"] == retry_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        assert bench.state(request_id) == "accepted"
        service.retry()
        until(lambda: bench.state(request_id) == "ready")
    assert [line.split()[0] for line in bench.ran] == ["first", "second", "second"]


def test_requests_wait_for_start_when_automatic_is_off(bench: Bench) -> None:
    bench.go_on.set()
    first, second = bench.send(), bench.send()
    with bench.service(automatic=False) as service:
        until(lambda: len(service.snapshot["waiting"]) == 2)
        now = service.snapshot
        assert {item["id"] for item in now["waiting"]} == {first, second}
        assert not any(item["starts_alone"] for item in now["waiting"])
        assert now["can_start"]
        assert "Press Start" in now["text"]
        service.start_request(second)
        until(lambda: bench.state(second) == "ready")
        assert bench.state(first) is None


def test_quitting_continues_from_the_same_place(bench: Bench) -> None:
    request_id = bench.send()
    with bench.service(automatic=False) as service:
        until(lambda: service.snapshot["waiting"])
        service.start_request(request_id)
        until(lambda: len(bench.ran) == 2)
        assert service.is_working
    assert not [t for t in threading.enumerate() if t.name == "worker"]
    assert bench.checkpoint(request_id)["completed"] == ["first"]
    assert bench.checkpoint(request_id)["finished"] is None
    bench.go_on.set()
    # The window promised that the request goes on, so nobody has to press Start again.
    with bench.service(automatic=False):
        until(lambda: bench.state(request_id) == "ready")
    assert [line.split()[0] for line in bench.ran] == ["first", "second", "second"]


def test_new_settings_wait_for_the_running_request(bench: Bench) -> None:
    first = bench.send()
    with bench.service() as service:
        until(lambda: len(bench.ran) == 2)
        service.save({"automatic": False, "limits": {"ai_calls": 10}})
        assert service.snapshot["settings_wait"]
        assert service.is_working
        assert service.snapshot["settings"]["automatic"] is False
        second = bench.send()
        bench.go_on.set()
        until(lambda: bench.state(first) == "ready")
        until(lambda: [item["id"] for item in service.snapshot["waiting"]] == [second])
        assert not service.snapshot["settings_wait"]
        assert bench.state(second) is None, "automatic is off now"
    assert load_worker_config(bench.folders.config).limits.ai_calls == 10


def test_a_new_engine_starts_at_once_when_nothing_runs(bench: Bench) -> None:
    with bench.service() as service:
        until(lambda: service.snapshot["engine"]["state"] == "ready")
        service.pause(True)
        service.save({"engine": {"name": "gemini"}})
        until(lambda: len(bench.engines) == 2)
        until(lambda: service.snapshot["engine"]["state"] == "ready")
        assert "Gemini" in service.snapshot["engine"]["text"]
        assert service.snapshot["state"] == "paused", "a pause survives new settings"


def test_a_pause_of_the_same_engine_survives_new_settings(bench: Bench) -> None:
    bench.failure = EngineError("rate_limited")
    bench.send()
    with bench.service() as service:
        until(lambda: service.snapshot["can_retry"], 30)
        service.save({"limits": {"ai_calls": 10}})
        until(lambda: len(bench.engines) == 2)
        until(lambda: service.snapshot["can_retry"])
        assert len(bench.ran) == 2


def test_a_wrong_setting_changes_nothing(bench: Bench) -> None:
    with bench.service() as service:
        with pytest.raises(ConfigError):
            service.save({"limits": {"ai_calls": 0}})
        assert service.snapshot["settings"]["limits"]["ai_calls"] == 180
        assert len(bench.engines) == 1


def test_sample_data_never_answers_a_real_request_by_itself(bench: Bench) -> None:
    bench.go_on.set()
    request_id = bench.send()
    service = WorkerService(bench.folders, {}, bench.make)
    service.start()
    try:
        service.save({"exchange_folder": str(bench.shared)})
        until(lambda: service.snapshot["waiting"])
        assert service.snapshot["holds_samples"]
        assert bench.state(request_id) is None
        service.save({"engine": {"name": "codex"}})
        until(lambda: bench.state(request_id) == "ready")
    finally:
        service.stop()


def test_a_real_search_never_goes_on_with_sample_data(bench: Bench) -> None:
    request_id = bench.send()
    with bench.service():
        until(lambda: len(bench.ran) == 2)
    with bench.service(automatic=False, engine={"name": "mock"}) as service:
        until(lambda: service.snapshot["waiting"])
        assert not service.snapshot["waiting"][0]["starts_alone"]
        bench.go_on.set()
        service.start_request(request_id)
        until(lambda: bench.state(request_id) == "ready")
    names = [line.split()[0] for line in bench.ran]
    assert names == ["first", "second", "first", "second"], "nothing real was used again"


def test_a_missing_folder_is_explained_and_found_again(bench: Bench, tmp_path: Path) -> None:
    later = tmp_path / "later"
    with bench.service(exchange_folder=str(later)) as service:
        until(lambda: service.snapshot["state"] == "problem")
        now = service.snapshot
        assert "OneDrive" in now["text"]
        assert now["folder"]["state"] == "problem"
        assert not later.exists(), "an empty new folder would hide that the real one moved"
        later.mkdir()
        service.retry()
        until(lambda: service.snapshot["state"] == "idle")
        until(lambda: service.snapshot["folder"]["state"] == "ready")


def test_a_folder_that_disappears_is_noticed(bench: Bench) -> None:
    with bench.service() as service:
        until(lambda: service.snapshot["state"] == "idle")

        def moved() -> bool:
            try:  # Windows refuses while the worker writes a file in it.
                bench.shared.rename(bench.shared.with_name("moved"))
            except PermissionError:
                return False
            return True

        until(moved)
        service.look_again()
        until(lambda: service.snapshot["state"] == "problem")
        assert service.snapshot["folder"]["state"] == "problem"


def test_a_signed_out_engine_is_shown(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    health = EngineHealth(ready=False, code="not_signed_in")
    with bench.service() as service:
        until(lambda: service.snapshot["engine"]["state"] == "ready")
        bench.engines[0].health = health
        service.look_again()
        until(lambda: service.snapshot["engine"]["state"] == "problem")
        assert "codex login" in service.snapshot["engine"]["text"]
        # "Test connection" uses the same checks as doctor, with an engine of its own.
        tested = FakeEngine("codex")
        tested.health = health
        monkeypatch.setattr(build, "make_engine", lambda config, folders: tested)
        found = {check.name: check.state for check in service.test()}
        assert (found["Shared folder"], found["Codex sign-in"]) == ("ok", "problem")


@pytest.mark.parametrize("before", ["claude", "codex"])
def test_connecting_claude_in_the_app_ends_the_pause(bench: Bench, before: str) -> None:
    bench.go_on.set()
    with bench.service(engine={"name": before}) as service:
        until(lambda: service.snapshot["engine"]["state"] == "ready")
        bench.failure = EngineError("not_signed_in")
        request_id = bench.send()
        service.look_again()  # Otherwise the worker looks every 10 seconds.
        until(lambda: service.snapshot["state"] == "problem")
        assert bench.state(request_id) == "accepted"
        service.take_claude()
        assert service.snapshot["state"] == "problem", "nothing happened yet"
        bench.folders.claude_connected.touch()
        service.take_claude()
        assert not bench.folders.claude_connected.exists()
        until(lambda: bench.state(request_id) == "ready")
        assert service.config.engine.name == "claude"


def test_a_mistake_in_the_file_is_shown_and_can_be_corrected(bench: Bench) -> None:
    bench.folders.root.mkdir()
    bench.folders.config.write_text("[limits]\nai_calls = 0\n")
    with bench.service() as service:
        assert service.snapshot["state"] == "problem"
        assert "limits.ai_calls" in service.snapshot["text"]
        bench.folders.config.write_text("[limits]\nai_calls = 7\n")
        service.retry()
        until(lambda: service.snapshot["state"] == "idle")
        assert service.snapshot["settings"]["limits"]["ai_calls"] == 7


def test_a_mistake_in_the_program_does_not_end_the_worker(bench: Bench) -> None:
    def broken(*_: Any) -> Any:
        raise RuntimeError("a mistake")

    with bench.service() as service:
        until(lambda: service.snapshot["state"] == "idle")
        worker = service._worker
        assert worker is not None
        worker.run_next = broken  # type: ignore[method-assign]
        service.look_again()
        until(lambda: service.snapshot["state"] == "problem")
        service.retry()
        until(lambda: service.snapshot["state"] == "idle")


def test_the_buttons_do_nothing_after_the_end(bench: Bench) -> None:
    with bench.service() as service:
        pass
    service.stop()
    service.pause(True)
    service.retry()
    never_started = WorkerService(bench.folders, {}, bench.make)
    never_started.stop()

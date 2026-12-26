"""Both programs on one Windows laptop: Dad opens his app, and searching is simply there."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from jobhelper.app.companion import Companion, worker_command
from tests.e2e.tools import program_command, running, until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows hides the worker")


def worker_of(data: Path) -> Companion:
    program = Path(program_command("JOBHELPER_PROGRAM", "app")[0])
    beside = program.with_name("worker") / "JobHelperWorker.exe"
    command = [str(beside)] if beside.is_file() else worker_command(wanted=True)
    assert command is not None
    return Companion(command, data / "app" / "exchange", data / "worker")


def test_the_worker_comes_with_the_app_and_goes_on_without_it(tmp_path: Path) -> None:
    data = tmp_path / "data"
    settings = data / "worker" / "config.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text('[engine]\nname = "mock"\n', encoding="utf-8")  # No real AI in a test.
    worker = worker_of(data)
    try:
        with running(data, "--one-laptop") as program:
            origin, _, token = program.address.partition("/#token=")
            headers = {"Authorization": f"Bearer {token}"}
            with httpx.Client(base_url=origin, headers=headers, timeout=20) as api:
                until(
                    lambda: api.get("/api/session").json()["helper_state"] == "ready",
                    seconds=60,
                    what="the start of the worker",
                )
                assert api.get("/api/session").json()["helper_here"]
        beat = worker.exchange / "worker" / "heartbeat.json"
        last = beat.stat().st_mtime_ns
        until(lambda: beat.stat().st_mtime_ns != last, seconds=90, what="the next sign of life")
    finally:
        stopped = worker.stop()
    assert stopped, "an update can stop it"
    lines = settings.read_text("utf-8")
    assert "exchange_folder" in lines
    assert "codex" not in lines, "the chosen AI stays"
    names = subprocess.run(
        ["C:/Windows/System32/tasklist.exe"], capture_output=True, text=True, check=True
    ).stdout
    assert "JobHelperWorker.exe" not in names

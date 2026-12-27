"""Both programs on one Windows laptop: Dad opens his app, and searching is simply there."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from docx import Document

from jobhelper.app.companion import Companion, worker_command
from tests.claude_tools import PretendClaude
from tests.e2e.tools import ROOT, Program, program_command, running, until
from tests.old_data import fill

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Only Windows hides the worker")


def worker_of(data: Path) -> Companion:
    program = Path(program_command("JOBHELPER_PROGRAM", "app")[0])
    beside = program.with_name("worker") / "JobHelperWorker.exe"
    command = [str(beside)] if beside.is_file() else worker_command(wanted=True)
    assert command is not None
    return Companion(command, data / "app" / "exchange", data / "worker")


@contextmanager
def server(program: Program) -> Iterator[httpx.Client]:
    origin, _, token = program.address.partition("/#token=")
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=origin, headers=headers, timeout=20) as api:
        yield api


def test_the_worker_comes_with_the_app_and_goes_on_without_it(tmp_path: Path) -> None:
    data = tmp_path / "data"
    settings = data / "worker" / "config.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text('[engine]\nname = "mock"\n', encoding="utf-8")  # No real AI in a test.
    worker = worker_of(data)
    try:
        with running(data, "--one-laptop") as program, server(program) as api:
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
    assert "claude" not in lines, "the chosen AI stays"
    names = subprocess.run(
        ["C:/Windows/System32/tasklist.exe"], capture_output=True, text=True, check=True
    ).stdout
    assert "JobHelperWorker.exe" not in names


def test_one_button_connects_claude_and_then_a_resume_is_read(tmp_path: Path) -> None:
    """Both real programs, and a pretend Claude Code that knows one answer."""
    data = tmp_path / "data"
    samples = ROOT / "fixtures"
    answers = json.loads((samples / "engine" / "extract_profile.json").read_text("utf-8"))
    claude = PretendClaude(tmp_path / "pretend claude")
    claude.set(answer=answers["saved"][0]["answer"])
    contact = json.loads((samples / "sample_person" / "contact.json").read_text("utf-8"))
    resume = (samples / "sample_person" / "resume_sparse.docx").read_bytes()
    worker = worker_of(data)
    try:
        with (
            running(data, "--one-laptop", claude=claude.command) as program,
            server(program) as api,
        ):

            def session(name: str) -> object:
                return api.get("/api/session").json()[name]

            until(
                lambda: session("claude") == {"state": "not_connected", "problem": None},
                seconds=60,
                what="the first look for Claude",
            )
            assert api.post("/api/settings/claude").is_success
            until(
                lambda: session("claude") == {"state": "connected", "problem": None},
                seconds=60,
                what="connecting Claude",
            )
            until(lambda: session("helper_state") == "ready", seconds=60, what="the worker")
            assert session("chat_ready")
            upload = {"X-File-Name": "resume.docx"}
            assert api.post("/api/profile/upload", content=resume, headers=upload).is_success
            assert api.put("/api/contact", json=contact).is_success
            text = api.post("/api/profile/preview").json()
            agreed = {"confirmed_sha256": text["sha256"]}
            assert api.post("/api/profile/extract", json=agreed).is_success
            draft = until(
                lambda: api.get("/api/profile").json()["draft"], seconds=60, what="reading"
            )
    finally:
        assert worker.stop()
    assert draft["data"]["headline"] == "Warehouse worker"
    sent = " ".join(call["prompt"] for call in claude.questions)
    assert "Loaded and unloaded trucks" in sent
    assert contact["full_name"] not in sent
    assert contact["email"] not in sent


def test_the_chat_changes_a_resume_and_writes_a_letter(tmp_path: Path) -> None:
    """With the jobs of version 0.10.0, as after the first update on Dad's laptop."""
    data = tmp_path / "data"
    fill("0.10.0", data / "app" / "data" / "jobhelper.db", data / "files")
    contact = json.loads((ROOT / "fixtures/sample_person/contact.json").read_text("utf-8"))
    said = "I repaired 9 forklifts"
    claude = PretendClaude(tmp_path / "pretend claude")
    claude.sign_in()
    orders = (
        f"<change_resume>\nAdd: {said}\n</change_resume>\n<change_letter>\nWrite a cover letter"
    )
    added = {
        "place": "E1",
        "text": "Repaired 9 forklifts",
        "source_ids": ["HIS_WORDS"],
        "why": "You asked for this.",
        "his_words": said,
    }
    sentences = [
        ("I am applying for this position.", "JOB"),
        ("I supervised a team of 18 across two shifts.", "E1B1"),
        ("I reduced late dispatches by 22% in one year.", "E1B2"),
    ]
    letter = {
        "greeting": "Dear Hiring Manager,",
        "paragraphs": [[{"text": text, "source_ids": [source]}] for text, source in sentences],
    }
    claude.set(
        pieces=["I will do both.\n", orders, "\n</change_letter>"],
        answers={
            "added": {"lines": [], "order": [], "added": [added], "removed": [], "not_done": ""},
            "letter": {"letter": letter},
        },
    )
    worker = worker_of(data)
    try:
        with (
            running(data, "--one-laptop", claude=claude.command) as program,
            server(program) as api,
        ):
            until(lambda: api.get("/api/session").json()["chat_ready"], seconds=60, what="the chat")
            job = until(
                lambda: next(
                    (
                        job["id"]
                        for job in api.get("/api/jobs").json()["jobs"]
                        if api.get(f"/api/chats/{job['id']}").json()["messages"]
                    ),
                    None,
                ),
                what="the job with a chat",
            )
            before = api.get(f"/api/jobs/{job}").json()["resume_path"]
            question = {"text": f"Please add that {said}, and write a cover letter"}
            answer = api.post(f"/api/chats/{job}/messages", json=question, timeout=120)
            assert answer.is_success, answer.text
            last = api.get(f"/api/chats/{job}").json()["messages"][-1]
            now = api.get(f"/api/jobs/{job}").json()
    finally:
        assert worker.stop()
    assert last["text"].strip() == "I will do both."
    states = [(made["kind"], made["state"], made["problem"]) for made in last["changes"]]
    assert states == [("resume", "done", None), ("cover_letter", "done", None)]
    assert now["resume_path"] != before
    assert "Repaired 9 forklifts" in words(now["resume_path"])
    assert "team of 18" in words(now["cover_letter_path"])
    assert contact["full_name"] in words(now["cover_letter_path"])
    sent = " ".join(call["prompt"] for call in claude.questions)
    assert contact["full_name"] not in sent
    assert contact["email"] not in sent


def words(path: str) -> str:
    return "\n".join(paragraph.text for paragraph in Document(path).paragraphs)

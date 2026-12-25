"""From a resume file to an approved profile (SPEC.md Sections 8 and 14.1)."""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from jobhelper.app.poller import Poller
from jobhelper.shared.config import load_worker_config
from jobhelper.shared.exchange import AppExchange, build_result_zip
from jobhelper.shared.logging import configure_logging, set_private_details
from jobhelper.shared.models import StatusFile, utc_now
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.main import make_worker
from jobhelper.worker.runner import Worker
from tests.integration.app_tools import AppUnderTest, running_app

SAMPLES = Path("fixtures/sample_person")
CONTACT = json.loads((SAMPLES / "contact.json").read_text(encoding="utf-8"))
PROFILE = json.loads((SAMPLES / "profile.json").read_text(encoding="utf-8"))
PRIVATE = ["Rivera", "sam.rivera", "5555", "Villa 12", "Sample Street"]


class Clock:
    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, clock: Clock) -> Iterator[AppUnderTest]:
    with running_app(tmp_path, clock=clock) as made:
        made.connect_folder()
        yield made
    set_private_details(None)


@pytest.fixture
def worker(app: AppUnderTest) -> Worker:
    folders = WorkerFolders(app.root / "worker")
    changes = {
        "exchange_folder": str(app.root / "exchange"),
        "engine": {"name": "mock", "scenario": "success"},
    }
    return make_worker(load_worker_config(folders.config, changes), folders)


def upload(app: AppUnderTest, name: str = "Sam Rivera CV.docx", **changes: Any) -> Any:
    data = changes.get("data") or (SAMPLES / "resume_detailed.docx").read_bytes()
    return app.client.post(
        "/api/profile/upload", content=data, headers={"X-File-Name": quote(name)}
    )


def send_resume(app: AppUnderTest) -> str:
    assert upload(app).status_code == 200
    assert app.client.put("/api/contact", json=CONTACT).status_code == 200
    preview = app.client.post("/api/profile/preview").json()
    answer = app.client.post("/api/profile/extract", json={"confirmed_sha256": preview["sha256"]})
    assert answer.status_code == 200, answer.text
    return str(answer.json()["id"])


def put_draft(app: AppUnderTest, profile: Any = PROFILE) -> Any:
    return app.client.put("/api/profile/draft", json=profile)


def exchange_text(app: AppUnderTest) -> str:
    folder = app.root / "exchange"
    return "".join(p.read_text("utf-8") for p in folder.rglob("*.json"))


# --- The whole way ---


async def test_sams_profile_can_be_reviewed_and_approved(app: AppUnderTest, worker: Worker) -> None:
    logger = configure_logging(app.folders.logs, "app.log")
    info = upload(app).json()
    assert info["resume"]["file_name"] == "Sam Rivera CV.docx"
    assert (app.folders.original_resume / "Sam Rivera CV.docx").is_file()

    guess = app.client.get("/api/contact").json()
    assert (guess["confirmed"], guess["name_found"]) == (False, True)
    assert guess["details"]["email"] == CONTACT["email"]
    assert app.client.post("/api/profile/preview").json()["error"]["code"] == "no_contact"
    assert app.client.put("/api/contact", json=CONTACT).json()["confirmed"]

    preview = app.client.post("/api/profile/preview").json()
    assert "[EMAIL]" in preview["text"]
    assert not [word for word in PRIVATE if word in preview["text"]]
    app.client.post("/api/profile/extract", json={"confirmed_sha256": preview["sha256"]})
    sent = next((app.root / "exchange" / "requests").iterdir())
    assert json.loads(sent.read_text("utf-8"))["payload"] == {"resume_text": preview["text"]}
    app.state.requests.poll()
    assert app.client.get("/api/profile").json()["request"]["state"] == "queued"

    assert await worker.run_next()
    app.state.requests.poll()
    info = app.client.get("/api/profile").json()
    assert info["request"]["state"] == "imported"
    assert not info["request"]["active"]
    assert info["approved"] is None
    assert info["draft"]["version"] == 1

    draft = info["draft"]["data"]
    draft["headline"] = "Warehouse and fleet supervisor"
    assert put_draft(app, draft).json()["draft"]["data"]["headline"] == draft["headline"]
    info = app.client.post("/api/profile/approve").json()
    assert info["draft"] is None
    assert info["questions"] == []
    assert info["approved"]["data"]["headline"] == draft["headline"]
    assert info["approved"]["approved_at"]

    # Repeating everything changes nothing.
    app.state.requests.poll()
    assert not await worker.run_next()
    assert app.client.get("/api/profile").json() == info
    text = exchange_text(app) + (app.folders.logs / "app.log").read_text("utf-8")
    assert not [word for word in PRIVATE if word in text]
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    assert logging.getLogger("jobhelper") is logger


# --- Resume and preview ---


def test_the_same_file_is_not_copied_twice(app: AppUnderTest) -> None:
    upload(app)
    assert upload(app).json()["resume"]["file_name"] == "Sam Rivera CV.docx"
    other = (SAMPLES / "resume_sparse.docx").read_bytes()
    assert upload(app, data=other).json()["resume"]["file_name"] == "Sam Rivera CV (2).docx"
    assert len(list(app.folders.original_resume.iterdir())) == 2


@pytest.mark.parametrize(
    "name", ["..\\..\\evil.docx", "C:\\x\\evil.docx", "/etc/evil.docx", "%2e%2e%2fevil.docx"]
)
def test_a_file_name_cannot_choose_another_folder(app: AppUnderTest, name: str) -> None:
    assert upload(app, name).status_code == 200
    assert [p.parent for p in app.root.rglob("*evil*")] == [app.folders.original_resume]


def test_a_name_in_any_language_is_kept(app: AppUnderTest) -> None:
    name = "سيرة ذاتية.docx"
    assert upload(app, name).json()["resume"]["file_name"] == name


def test_a_refused_file_leaves_everything_as_it_was(app: AppUnderTest) -> None:
    before = upload(app).json()
    answer = upload(app, "old.doc", data=b"\xd0\xcf\x11\xe0")
    assert (answer.status_code, answer.json()["error"]["code"]) == (400, "wrong_file_type")
    assert app.client.get("/api/profile").json() == before
    assert not list(app.root.rglob("old*"))


def test_only_the_text_that_was_read_can_be_sent(app: AppUnderTest) -> None:
    upload(app)
    app.client.put("/api/contact", json=CONTACT)
    preview = app.client.post("/api/profile/preview").json()
    # Dad goes back and corrects his details, so the text is different now.
    app.client.put("/api/contact", json={**CONTACT, "full_name": "Example Freight"})
    answer = app.client.post("/api/profile/extract", json={"confirmed_sha256": preview["sha256"]})
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "text_changed")
    assert not (app.root / "exchange" / "requests").exists()


@pytest.mark.parametrize(
    ("change", "path", "problem"),
    [
        ({"email": "sam.example.com"}, "email", "not_an_email"),
        ({"phone": "12345"}, "phone", "not_a_phone"),
        ({"full_name": "  "}, "full_name", "string_too_short"),
    ],
)
def test_wrong_contact_details_are_not_saved(
    app: AppUnderTest, change: dict[str, str], path: str, problem: str
) -> None:
    answer = app.client.put("/api/contact", json=CONTACT | change)
    assert answer.status_code == 422
    assert answer.json()["error"]["fields"] == [{"path": path, "problem": problem}]
    assert not app.client.get("/api/contact").json()["confirmed"]


# --- Draft and approval ---


def test_editing_an_approved_profile_starts_a_new_version(app: AppUnderTest) -> None:
    app.client.put("/api/contact", json=CONTACT)
    put_draft(app)
    app.client.post("/api/profile/approve")
    changed = PROFILE | {"headline": "Another headline"}
    info = put_draft(app, changed).json()
    assert info["approved"]["data"]["headline"] == PROFILE["headline"]
    assert (info["approved"]["version"], info["draft"]["version"]) == (1, 2)
    assert app.client.delete("/api/profile/draft").json()["draft"] is None
    put_draft(app, changed)
    assert app.client.post("/api/profile/approve").json()["approved"]["version"] == 2
    with app.state.db.reading() as connection:
        states = [row["state"] for row in connection.execute("SELECT state FROM profiles")]
    assert states == ["replaced", "approved"]


def test_the_only_draft_cannot_be_thrown_away(app: AppUnderTest) -> None:
    put_draft(app)
    assert app.client.delete("/api/profile/draft").status_code == 409
    assert app.client.get("/api/profile").json()["draft"]


def test_contact_details_cannot_be_approved_inside_a_profile(app: AppUnderTest) -> None:
    app.client.put("/api/contact", json=CONTACT)
    profile = copy.deepcopy(PROFILE)
    profile["experience"][1]["bullets"][0]["text"] = "Call Sam Rivera on +974 5555 0100"
    put_draft(app, profile)
    answer = app.client.post("/api/profile/approve")
    assert answer.status_code == 422
    found = {(f["path"], f["problem"]) for f in answer.json()["error"]["fields"]}
    path = "experience.1.bullets.0.text"
    assert found == {(path, "name"), (path, "phone")}
    assert "5555" not in answer.text
    assert app.client.get("/api/profile").json()["approved"] is None


def test_a_blank_field_is_named(app: AppUnderTest) -> None:
    profile = copy.deepcopy(PROFILE)
    profile["experience"][0]["title"] = " "
    profile["education"][0]["start"] = "20"
    fields = put_draft(app, profile).json()["error"]["fields"]
    assert [f["path"] for f in fields] == ["experience.0.title", "education.0.start"]


def test_approving_needs_a_draft_and_contact_details(app: AppUnderTest) -> None:
    assert app.client.post("/api/profile/approve").json()["error"]["code"] == "no_contact"
    app.client.put("/api/contact", json=CONTACT)
    assert app.client.post("/api/profile/approve").json()["error"]["code"] == "no_draft"


# --- Requests ---


def write_status(app: AppUnderTest, request_id: str, state: Any, **more: Any) -> None:
    status = StatusFile(request_id=request_id, state=state, updated_at=utc_now(), **more)
    folder = app.root / "exchange" / "status"
    folder.mkdir(exist_ok=True)
    (folder / f"{request_id}.json").write_text(status.model_dump_json(), "utf-8")


def write_result(app: AppUnderTest, request_id: str, data: bytes | None = None) -> None:
    folder = app.root / "exchange" / "results"
    folder.mkdir(exist_ok=True)
    content = json.dumps({"profile": PROFILE, "questions_for_review": ["Which year?"]}).encode()
    data = data or build_result_zip(
        request_id=request_id,
        kind="profile",
        state="ready",
        engine="mock",
        files={"profile.json": content},
    )
    (folder / f"{request_id}.zip").write_bytes(data)


def ack(app: AppUnderTest, request_id: str) -> str | None:
    found = AppExchange(app.root / "exchange").acknowledgement(request_id)
    return found.result if found else None


def test_only_one_resume_is_read_at_a_time(app: AppUnderTest) -> None:
    request_id = send_resume(app)
    sha = app.client.post("/api/profile/preview").json()["sha256"]
    again = app.client.post("/api/profile/extract", json={"confirmed_sha256": sha})
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_running")
    assert len(list((app.root / "exchange" / "requests").iterdir())) == 1
    cancelled = app.client.post(f"/api/requests/{request_id}/cancel").json()
    assert (cancelled["state"], cancelled["active"]) == ("cancelled", False)
    assert (
        app.client.post("/api/profile/extract", json={"confirmed_sha256": sha}).status_code == 200
    )


def test_progress_and_failure_are_shown(app: AppUnderTest) -> None:
    request_id = send_resume(app)
    write_status(app, request_id, "running", message="Reading your resume", stage_number=1)
    app.state.requests.poll()
    shown = app.client.get("/api/profile").json()["request"]
    assert (shown["state"], shown["message"]) == ("running", "Reading your resume")
    write_status(
        app, request_id, "failed", message="Please try again.", error_code="invalid_output"
    )
    app.state.requests.poll()
    shown = app.client.get("/api/profile").json()["request"]
    assert (shown["state"], shown["active"]) == ("failed", False)
    assert (shown["error_code"], shown["error_message"]) == ("invalid_output", "Please try again.")
    assert ack(app, request_id) == "imported"  # So both sides can delete the files later.


def test_a_cancelled_request_ignores_a_late_result(app: AppUnderTest) -> None:
    request_id = send_resume(app)
    app.client.post(f"/api/requests/{request_id}/cancel")
    assert (app.root / "exchange" / "cancel" / f"{request_id}.json").exists()
    write_status(app, request_id, "ready")
    write_result(app, request_id)
    app.state.requests.poll()
    info = app.client.get("/api/profile").json()
    assert info["draft"] is None
    assert info["request"]["state"] == "cancelled"


def test_cancelling_works_while_the_shared_folder_is_gone(app: AppUnderTest) -> None:
    request_id = send_resume(app)
    folder = app.root / "exchange"
    folder.rename(app.root / "away")
    answer = app.client.post(f"/api/requests/{request_id}/cancel")
    assert answer.json()["state"] == "cancelled"
    app.state.requests.poll()
    assert not folder.exists()  # A new empty folder would hide the problem.
    (app.root / "away").rename(folder)
    app.state.requests.poll()
    assert (folder / "cancel" / f"{request_id}.json").exists()


def test_a_missing_folder_saves_nothing(app: AppUnderTest) -> None:
    upload(app)
    app.client.put("/api/contact", json=CONTACT)
    sha = app.client.post("/api/profile/preview").json()["sha256"]
    (app.root / "exchange").rename(app.root / "away")
    answer = app.client.post("/api/profile/extract", json={"confirmed_sha256": sha})
    assert (answer.status_code, answer.json()["error"]["code"]) == (503, "folder_missing")
    assert app.client.get("/api/profile").json()["request"] is None


def test_a_half_synced_result_is_not_a_problem(app: AppUnderTest, clock: Clock) -> None:
    request_id = send_resume(app)
    write_status(app, request_id, "ready")
    app.state.requests.poll()  # The ZIP has not arrived.
    write_result(app, request_id, b"PK\x03\x04 only the start")
    app.state.requests.poll()
    clock.now += timedelta(seconds=30)
    write_result(app, request_id)
    app.state.requests.poll()
    info = app.client.get("/api/profile").json()
    assert (info["request"]["state"], info["questions"]) == ("imported", ["Which year?"])
    assert ack(app, request_id) == "imported"


def test_a_damaged_result_is_asked_for_again_and_then_given_up(
    app: AppUnderTest, clock: Clock
) -> None:
    request_id = send_resume(app)
    write_status(app, request_id, "ready")
    write_result(app, request_id, b"damaged")
    app.state.requests.poll()
    assert ack(app, request_id) is None
    clock.now += timedelta(minutes=3)
    app.state.requests.poll()
    assert ack(app, request_id) == "repackage"
    clock.now += timedelta(minutes=30)
    app.state.requests.poll()
    info = app.client.get("/api/profile").json()["request"]
    assert (info["state"], info["error_code"]) == ("failed", "bad_result")


def test_a_valid_zip_with_wrong_content_imports_nothing(app: AppUnderTest) -> None:
    request_id = send_resume(app)
    write_status(app, request_id, "ready")
    bad = json.dumps({"profile": PROFILE | {"headline": ""}, "questions_for_review": []})
    data = build_result_zip(
        request_id=request_id,
        kind="profile",
        state="ready",
        engine="mock",
        files={"profile.json": bad.encode()},
    )
    write_result(app, request_id, data)
    app.state.requests.poll()
    info = app.client.get("/api/profile").json()
    assert info["draft"] is None
    assert info["request"]["state"] == "ready"


def test_a_stop_between_import_and_answer_is_repaired(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_id = send_resume(app)
    write_status(app, request_id, "ready")
    write_result(app, request_id)
    with monkeypatch.context() as patch:
        patch.setattr(AppExchange, "acknowledge", _disk_error)
        app.state.requests.poll()
    assert ack(app, request_id) is None
    assert app.client.get("/api/profile").json()["draft"]["version"] == 1
    app.state.requests.poll()
    assert ack(app, request_id) == "imported"
    assert app.client.get("/api/profile").json()["draft"]["version"] == 1


def _disk_error(*_: Any) -> None:
    raise OSError("disk")


# --- Shared folder and background check ---


class Dialog:
    def __init__(self, answer: Path | None) -> None:
        self.answer = answer

    def show(self) -> None: ...

    def choose_folder(self) -> Path | None:
        return self.answer


def test_the_shared_folder_comes_only_from_the_windows_dialog(app: AppUnderTest) -> None:
    address = "/api/settings/exchange-folder"
    assert app.client.post(address).json()["error"]["code"] == "no_window"
    app.state.desktop = Dialog(None)  # Dad pressed Cancel.
    before = app.client.get("/api/settings").json()
    assert app.client.post(address).json() == before
    other = app.root / "other"
    other.mkdir()
    app.state.desktop = Dialog(other)
    found = app.client.post(address, json={"folder": "C:\\evil"}).json()["connection"]
    assert found["folder"] == str(other)
    assert (found["folder_works"], found["folder_known"]) == (True, False)
    app.state.desktop = Dialog(app.root / "missing")
    assert app.client.post(address).json()["error"]["code"] == "folder_not_writable"
    assert app.client.get("/api/settings").json()["connection"]["folder"] == str(other)


async def test_the_background_check_reports_a_change_once(app: AppUnderTest) -> None:
    stream = app.state.events.listen()
    await anext(stream)
    poller = Poller(app.state, seconds=60)
    poller.look()
    poller.look()
    (app.root / "exchange" / "worker" / "heartbeat.json").unlink()
    poller.look()
    topics = [(await anext(stream)).topic for _ in range(4)]
    assert topics == ["session", "settings", "session", "settings"]
    app.state.events.publish("open")
    assert (await anext(stream)).topic == "open"
    await stream.aclose()

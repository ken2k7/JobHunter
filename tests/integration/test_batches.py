"""Searches on Dad's laptop: start, progress, cancel, import (SPEC.md Sections 4.4 and 20)."""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import types
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.app import tour as tour_module
from jobhelper.app.main import choose_folders, read_options
from jobhelper.app.services import batches as batches_module
from jobhelper.app.services.batches import BatchInfo, announcement
from jobhelper.app.tour import fill_tour
from jobhelper.app.windows import Notice
from jobhelper.shared.config import load_worker_config
from jobhelper.shared.exchange import AppExchange, WorkerExchange, build_result_zip
from jobhelper.shared.logging import set_private_details
from jobhelper.shared.models import StatusFile, utc_now
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.main import make_worker
from jobhelper.worker.runner import Worker
from tests.integration.app_tools import AppUnderTest, running_app

SAMPLES = Path("fixtures/sample_person")
CONTACT, PROFILE, PREFERENCES, EMPLOYERS = (
    json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))
    for name in ("contact", "profile", "preferences", "employers")
)


class Clock:
    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self) -> Any:
        return self.now


class Window:
    """Collects notifications instead of showing them."""

    def __init__(self) -> None:
        self.notices: list[str] = []
        self.on_notice: Callable[[], None] = lambda: None

    def show(self) -> None: ...

    def choose_folder(self) -> Path | None:
        return None

    def notify(self, text: str) -> None:
        self.notices.append(text)
        self.on_notice()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, clock: Clock) -> Iterator[AppUnderTest]:
    with running_app(tmp_path, clock=clock) as made:
        made.connect_folder()
        made.state.desktop = Window()
        made.client.put("/api/contact", json=CONTACT)
        made.client.put("/api/profile/draft", json=PROFILE)
        made.client.post("/api/profile/approve")
        made.client.put("/api/preferences", json=PREFERENCES)
        yield made
    set_private_details(None)


def notices(app: AppUnderTest) -> list[str]:
    assert isinstance(app.state.desktop, Window)
    return app.state.desktop.notices


def make(app: AppUnderTest, scenario: str = "success") -> Worker:
    folders = WorkerFolders(app.root / f"worker-{scenario}")
    changes = {
        "exchange_folder": str(app.root / "exchange"),
        "engine": {"name": "mock", "scenario": scenario},
        "limits": {"batches_per_day": 20},
    }
    return make_worker(load_worker_config(folders.config, changes), folders)


def start(app: AppUnderTest) -> dict[str, Any]:
    answer = app.client.post("/api/batches", json={})
    assert answer.status_code == 200, answer.text
    return newest(app)


def newest(app: AppUnderTest) -> dict[str, Any]:
    batch: dict[str, Any] = app.client.get("/api/batches").json()["batches"][0]
    return batch


def rows(app: AppUnderTest, query: str) -> list[dict[str, Any]]:
    with app.state.db.reading() as connection:
        return [dict(row) for row in connection.execute(query)]


def sent_payload(app: AppUnderTest, request_id: str) -> dict[str, Any]:
    folder = app.root / "exchange" / "requests"
    [file] = [path for path in folder.iterdir() if request_id in path.name]
    payload: dict[str, Any] = json.loads(file.read_text("utf-8"))["payload"]
    return payload


def acknowledged(app: AppUnderTest, request_id: str) -> bool:
    return AppExchange(app.root / "exchange").acknowledgement(request_id) is not None


# --- The whole way ---


async def test_a_search_is_sent_followed_and_imported_once(app: AppUnderTest) -> None:
    for employer in EMPLOYERS:
        body = {"name": employer["name"], "careers_url": employer["careers_url"] or ""}
        assert app.client.post("/api/employers", json=body).status_code == 200
    batch = start(app)
    request_id = batch["request"]["id"]
    assert (batch["outcome"], batch["day_number"], batch["job_count"]) == ("running", 1, 0)
    payload = sent_payload(app, request_id)
    assert payload["known_jobs"] == []
    assert payload["preferences"] == PREFERENCES
    assert CONTACT["full_name"] not in json.dumps(payload)

    states: list[Any] = []
    window = app.state.desktop
    assert isinstance(window, Window)
    window.on_notice = lambda: states.extend(rows(app, "SELECT files_state FROM jobs"))
    assert await make(app).run_next()
    app.state.requests.poll()
    batch = newest(app)
    assert batch["request"]["state"] == "imported"
    assert (batch["outcome"], batch["job_count"]) == ("few", 8)
    assert states == [{"files_state": "ready"}] * 8  # The files come before the notification.
    assert notices(app) == [
        "I found 8 good matches. I left out weaker matches instead of filling the list."
    ]
    assert acknowledged(app, request_id)
    jobs = rows(app, "SELECT * FROM jobs ORDER BY position")
    assert [job["position"] for job in jobs] == list(range(1, 9))
    assert (jobs[0]["company"], jobs[0]["fit_label"]) == ("Example Logistics", "strong")
    assert {(job["status_id"], job["files_state"]) for job in jobs} == {("to_apply", "ready")}
    assert all(job["description_text"] for job in jobs)
    events = rows(app, "SELECT kind, new_value, origin FROM job_events")
    assert events == [{"kind": "created", "new_value": "to_apply", "origin": "system"}] * 8
    details = app.client.get(f"/api/batches/{batch['id']}").json()
    assert (details["wanted"], details["counts"]["selected"]) == (10, 8)
    assert details["summary"].startswith("I found 8 jobs for you")
    assert details["searches"]
    checked = app.client.get("/api/employers").json()["employers"]
    assert "ok" in {employer["last_result"] for employer in checked}
    assert all(e["last_checked_at"] for e in checked if e["last_result"])

    # The same result again changes nothing, also after the app was closed.
    app.state.requests.poll()
    with running_app(app.root, clock=utc_now) as again:
        again.connect_folder()
        again.state.requests.poll()
        assert rows(again, "SELECT * FROM jobs ORDER BY position") == jobs
        assert len(rows(again, "SELECT * FROM job_events")) == 8


async def test_old_jobs_do_not_come_back(app: AppUnderTest) -> None:
    worker = make(app)
    start(app)
    await worker.run_next()
    app.state.requests.poll()
    with app.state.db.writing() as connection:
        connection.execute("UPDATE jobs SET status_id = 'applied', note = 'Called them'")
    first = rows(app, "SELECT * FROM jobs")

    second = start(app)
    assert second["day_number"] == 2
    known = sent_payload(app, second["request"]["id"])["known_jobs"]
    assert {job["fingerprint"] for job in known} == {job["fingerprint"] for job in first}
    await worker.run_next()
    app.state.requests.poll()
    assert rows(app, "SELECT * FROM jobs") == first
    assert newest(app)["outcome"] == "none"
    assert notices(app)[-1] == "No good matches this time. Try adding another role or location."


async def test_a_result_with_known_jobs_does_not_copy_them(app: AppUnderTest) -> None:
    """The worker should leave them out. If it does not, the import still recognizes them."""
    start(app)
    await make(app).run_next()
    app.state.requests.poll()
    first = rows(app, "SELECT * FROM jobs")
    old = AppExchange(app.root / "exchange").result(newest(app)["request"]["id"])
    assert old is not None
    files = dict(old.files)
    changed = json.loads(files["jobs/job_02.json"])  # The same page with another fingerprint.
    files["jobs/job_02.json"] = json.dumps(changed | {"fingerprint": "a" * 64}).encode()
    new = json.loads(files["jobs/job_03.json"])
    new |= {"fingerprint": "b" * 64, "canonical_url": "https://new.example.com/jobs/1"}
    files["jobs/job_03.json"] = json.dumps(new).encode()

    second = start(app)
    deliver(app, second["request"]["id"], files)
    app.state.requests.poll()
    jobs = rows(app, "SELECT * FROM jobs ORDER BY id")
    assert jobs[: len(first)] == first
    [added] = jobs[len(first) :]
    assert (added["fingerprint"], added["position"]) == ("b" * 64, 1)
    assert newest(app)["job_count"] == 1


def deliver(
    app: AppUnderTest, request_id: str, files: dict[str, bytes], state: Any = "ready"
) -> None:
    files = {name: data for name, data in files.items() if name != "manifest.json"}
    exchange = WorkerExchange(app.root / "exchange")
    exchange.write_result(
        request_id,
        build_result_zip(
            request_id=request_id, kind="batch", state=state, engine="mock", files=files
        ),
    )
    exchange.write_status(StatusFile(request_id=request_id, state=state, updated_at=utc_now()))


# --- Closing in the middle ---


async def test_closing_during_the_import_saves_nothing_and_it_is_repeated(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(app)
    await make(app).run_next()
    real = batches_module.import_batch

    def stop_late(*arguments: Any) -> None:
        real(*arguments)
        raise sqlite3.OperationalError("the laptop was switched off")

    monkeypatch.setattr(batches_module, "import_batch", stop_late)
    with pytest.raises(sqlite3.OperationalError):
        app.state.requests.poll()
    assert rows(app, "SELECT * FROM jobs") == []
    assert newest(app)["outcome"] == "running"
    assert not acknowledged(app, newest(app)["request"]["id"])
    monkeypatch.undo()
    app.state.requests.poll()
    assert newest(app)["job_count"] == len(rows(app, "SELECT * FROM jobs")) > 0


def test_a_search_is_saved_completely_or_not_at_all(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(AppExchange, "send", full)
    answer = app.client.post("/api/batches", json={})
    assert answer.json()["error"]["code"] == "folder_not_writable"
    assert app.client.get("/api/batches").json()["batches"] == []
    assert rows(app, "SELECT * FROM requests") == []


# --- Before a search ---


def test_a_search_needs_a_profile_and_preferences(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        app.connect_folder()

        def refused() -> str:
            answer = app.client.post("/api/batches", json={})
            assert answer.status_code == 409
            return str(answer.json()["error"]["code"])

        assert refused() == "no_approved_profile"
        app.client.put("/api/contact", json=CONTACT)
        app.client.put("/api/profile/draft", json=PROFILE)
        assert refused() == "no_approved_profile"
        app.client.post("/api/profile/approve")
        assert refused() == "no_preferences"
        app.client.put("/api/preferences", json=PREFERENCES)
        assert app.client.post("/api/batches", json={}).status_code == 200
        assert refused() == "already_running"
        assert len(app.client.get("/api/batches").json()["batches"]) == 1
    set_private_details(None)


def test_a_private_looking_address_does_not_stop_searches(app: AppUnderTest) -> None:
    """Old addresses go with each search, and a website could put an email in one."""
    start(app)
    with app.state.db.writing() as connection:
        connection.execute("UPDATE requests SET finished_at = 'x', state = 'imported'")
        connection.executemany(
            "INSERT INTO jobs (batch_id, position, fingerprint, company, title, posting_url, "
            "canonical_url, source, description_text, verification_json, fit_score, fit_label, "
            "fit_json, notes_json, resume_json, changes_json, created_at, updated_at) "
            "VALUES (1, ?, ?, 'x', 'x', ?, ?, 'x', '', '{}', 80, 'strong', '{}', '{}', '{}', "
            "'[]', 'x', 'x')",
            [
                (1, "a" * 64, "u", "https://example.com/jobs/1"),
                (2, "b" * 64, "u", f"https://example.com/jobs?by={CONTACT['email']}"),
            ],
        )
    batch = start(app)
    known = sent_payload(app, batch["request"]["id"])["known_jobs"]
    assert [job["fingerprint"] for job in known] == ["a" * 64]


def test_companies_that_are_off_are_not_sent(app: AppUnderTest) -> None:
    app.client.post("/api/employers", json={"name": "On"})
    found = app.client.post("/api/employers", json={"name": "Off"}).json()["employers"]
    off = next(e["id"] for e in found if e["name"] == "Off")
    app.client.patch(f"/api/employers/{off}", json={"enabled": False})
    payload = sent_payload(app, start(app)["request"]["id"])
    assert [employer["name"] for employer in payload["employers"]] == ["On"]


# --- Progress, stopping and trying again ---


def test_progress_shows_the_step_and_when_it_began(app: AppUnderTest, clock: Clock) -> None:
    request_id = start(app)["request"]["id"]
    assert newest(app)["request"]["started_at"] is None
    worker = WorkerExchange(app.root / "exchange")

    def progress(number: int, message: str) -> dict[str, Any]:
        worker.write_status(
            StatusFile.model_validate(
                {
                    "request_id": request_id,
                    "state": "running",
                    "stage": "x",
                    "stage_number": number,
                    "stage_count": 11,
                    "message": message,
                    "counts": {"found": number * 10},
                    "updated_at": utc_now(),
                }
            )
        )
        app.state.requests.poll()
        request: dict[str, Any] = newest(app)["request"]
        return request

    clock.now += timedelta(hours=3)  # The other laptop was off.
    first = progress(1, "Planning the search")
    clock.now += timedelta(minutes=5)
    second = progress(2, "Searching job websites")
    assert (second["stage_number"], second["stage_count"]) == (2, 11)
    assert second["message"] == "Searching job websites"
    assert second["counts"]["found"] == 20
    assert first["started_at"] == second["started_at"] > second["created_at"]


async def test_a_stopped_search_adds_nothing(app: AppUnderTest) -> None:
    batch = start(app)
    stopped = app.client.post(f"/api/requests/{batch['request']['id']}/cancel").json()
    assert stopped["state"] == "cancelled"
    assert not await make(app).run_next()
    app.state.requests.poll()
    assert newest(app)["outcome"] == "cancelled"
    assert rows(app, "SELECT * FROM jobs") == []
    assert notices(app) == []


async def test_a_failed_search_can_be_started_again(app: AppUnderTest) -> None:
    batch = start(app)
    request_id = batch["request"]["id"]
    refused = app.client.post(f"/api/requests/{request_id}/retry")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_finished")
    exchange = WorkerExchange(app.root / "exchange")
    exchange.write_status(
        StatusFile(request_id=request_id, state="failed", error_code="x", updated_at=utc_now())
    )
    app.state.requests.poll()
    assert newest(app)["outcome"] == "failed"
    assert notices(app) == ["This search didn't finish. Your saved jobs are safe."]

    new = app.client.post(f"/api/requests/{request_id}/retry").json()
    assert (new["type"], new["state"]) == ("batch", "queued")
    assert new["id"] != request_id
    assert [b["outcome"] for b in app.client.get("/api/batches").json()["batches"]] == [
        "running",
        "failed",
    ]


def test_a_search_can_have_its_own_instructions(app: AppUnderTest) -> None:
    text = "Jobs in Germany,\nin English"
    [first] = app.client.post("/api/batches", json={"instructions": f" {text} "}).json()["batches"]
    assert first["instructions"] == text
    request_id = first["request"]["id"]
    payload = sent_payload(app, request_id)
    assert payload["instructions"] == text
    # They are for this search only.
    assert payload["preferences"] == app.client.get("/api/preferences").json()["preferences"]

    app.client.post(f"/api/requests/{request_id}/cancel")
    again = app.client.post(f"/api/requests/{request_id}/retry").json()
    assert sent_payload(app, again["id"])["instructions"] == text
    app.client.post(f"/api/requests/{again['id']}/cancel")
    assert start(app)["instructions"] == ""


@pytest.mark.parametrize(
    ("text", "code"),
    [
        (f"Call me on {CONTACT['phone']}", "contact_details_found"),
        ("x" * 1001, "invalid_input"),
    ],
)
def test_instructions_that_cannot_be_sent_start_nothing(
    app: AppUnderTest, text: str, code: str
) -> None:
    answer = app.client.post("/api/batches", json={"instructions": text})
    assert (answer.status_code, answer.json()["error"]["code"]) == (422, code)
    assert text not in answer.text
    assert app.client.get("/api/batches").json()["batches"] == []


def test_other_work_can_be_started_again_too(app: AppUnderTest) -> None:
    request = app.client.post("/api/employers/find").json()["request"]
    app.client.post(f"/api/requests/{request['id']}/cancel")
    again = app.client.post(f"/api/requests/{request['id']}/retry").json()
    assert (again["type"], again["state"]) == ("employer_list", "queued")
    # A resume is only sent after Dad has read the text.
    with app.state.db.writing() as connection:
        connection.execute("UPDATE requests SET type = 'profile', finished_at = 'x'")
        connection.execute("UPDATE requests SET state = 'cancelled'")
    refused = app.client.post(f"/api/requests/{request['id']}/retry").json()
    assert refused["error"]["code"] == "text_not_confirmed"
    assert app.client.post("/api/requests/nothing/retry").status_code == 404


# --- Outcomes ---


async def test_a_partial_result_is_imported_and_named(app: AppUnderTest) -> None:
    start(app)
    await make(app, "partial").run_next()
    app.state.requests.poll()
    batch = newest(app)
    assert batch["outcome"] == "partial"
    assert batch["job_count"] > 0
    assert notices(app)[0].startswith(f"{batch['job_count']} jobs are ready. Some ")


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ({"outcome": "ready", "job_count": 8}, "8 new jobs are ready."),
        ({"outcome": "ready", "job_count": 1}, "1 new job is ready."),
        (
            {"outcome": "partial", "job_count": 6, "websites_failed": True},
            "6 jobs are ready. Some websites could not be checked.",
        ),
        ({"outcome": "partial", "job_count": 6}, "6 jobs are ready. Some work did not finish."),
        ({"outcome": "cancelled"}, None),
    ],
)
def test_the_notification_is_true(changes: dict[str, Any], text: str | None) -> None:
    request = {
        **dict.fromkeys(["stage_number", "stage_count", "error_code", "error_message"]),
        **{"id": "x", "type": "batch", "state": "imported", "active": False, "message": ""},
        **{"counts": {}, "warnings": [], "created_at": "x", "started_at": None, "finished_at": "x"},
    }
    batch = {
        **{"id": 1, "local_date": "2026-12-26", "day_number": 1, "created_at": "x"},
        **{"job_count": 0, "websites_failed": False, "request": request},
        "instructions": "",
    }
    assert announcement(BatchInfo.model_validate(batch | changes)) == text


def test_searches_are_numbered_again_each_day(app: AppUnderTest, clock: Clock) -> None:
    def number() -> tuple[str, int]:
        batch = start(app)
        app.client.post(f"/api/requests/{batch['request']['id']}/cancel")
        return batch["local_date"], batch["day_number"]

    first, second = number(), number()
    clock.now += timedelta(days=1)
    third = number()
    assert (first[1], second[1], third[1]) == (1, 2, 1)
    assert first[0] == second[0] < third[0]


async def test_company_checks_do_not_depend_on_the_second_they_were_saved(
    app: AppUnderTest, clock: Clock
) -> None:
    clock.now -= timedelta(seconds=30)  # The app has one clock for companies and searches.
    for employer in EMPLOYERS:
        body = {"name": employer["name"], "careers_url": employer["careers_url"] or ""}
        assert app.client.post("/api/employers", json=body).status_code == 200
    start(app)
    assert await make(app).run_next()
    app.state.requests.poll()
    checked = app.client.get("/api/employers").json()["employers"]
    assert "ok" in {employer["last_result"] for employer in checked}


def test_a_company_changed_during_the_search_keeps_the_new_page(app: AppUnderTest) -> None:
    [employer] = app.client.post(
        "/api/employers", json={"name": "Changed", "careers_url": "old.example.com"}
    ).json()["employers"]
    request_id = start(app)["request"]["id"]
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE employers SET careers_url = 'https://new.example.com', "
            "updated_at = '2999-01-01T00:00:00Z'"
        )
    check = {"employer_id": employer["id"], "checked_at": "2026-12-26T10:00:00Z", "result": "ok"}
    result = {
        **{"summary": "None", "counts": {}, "searches": [], "failed_sources": [], "warnings": []},
        **{"job_files": [], "employer_checks": [check | {"adapter": "lever"}]},
    }
    deliver(app, request_id, {"batch.json": json.dumps(result).encode()})
    app.state.requests.poll()
    assert newest(app)["outcome"] == "none"
    [saved] = app.client.get("/api/employers").json()["employers"]
    assert (saved["last_result"], saved["adapter"]) == (None, None)


def test_the_message_stays_closed(app: AppUnderTest) -> None:
    assert app.client.get("/api/batches").json()["seen_batch"] == 0
    app.client.put("/api/settings", json={"seen_batch": 3})
    assert app.client.get("/api/batches").json()["seen_batch"] == 3
    assert app.client.get("/api/batches/99").status_code == 404


# --- Sample jobs ---


def test_sample_jobs_open_in_their_own_window(app: AppUnderTest, tmp_path: Path) -> None:
    opened: list[bool] = []
    app.state.open_tour = lambda: opened.append(True)
    assert app.client.post("/api/look-around").status_code == 200
    assert opened == [True]
    assert app.client.get("/api/batches").json()["batches"] == []

    with running_app(tmp_path / "tour", sample_data=True) as tour:
        fill_tour(tour.state)
        fill_tour(tour.state)
        [batch] = tour.client.get("/api/batches").json()["batches"]
        assert batch["job_count"] == 8
        session = tour.client.get("/api/session").json()
        assert (session["sample_data"], session["setup_complete"]) == (True, True)
        today = tour.state.clock().astimezone().date().isoformat()
        assert all(job["closes_on"] is None or job["closes_on"] >= today for job in jobs_of(tour))
        assert tour.client.post("/api/look-around").status_code == 409


def jobs_of(app: AppUnderTest) -> list[dict[str, Any]]:
    return rows(app, "SELECT * FROM jobs ORDER BY position")


def test_the_second_window_is_the_same_program(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []

    def start(command: list[str], env: dict[str, str]) -> None:
        assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"  # A program of its own.
        started.append(command)

    monkeypatch.setattr(tour_module.subprocess, "Popen", start)
    tour_module.open_tour()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    tour_module.open_tour()
    assert started == [
        [sys.executable, "-m", "jobhelper.app.main", "--look-around"],
        [sys.executable, "--look-around"],
    ]
    options = read_options(["--look-around"])
    folders = choose_folders(None, sample=True, tour=options.look_around)
    assert folders.data_root.parent.name == "JobHelperTour"


# --- The Windows notification ---


def test_a_click_on_the_notification_opens_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Windows toolkit is replaced, so this checks our side of it only."""

    class Signal(list[Any]):
        def __iadd__(self, handler: Any) -> Signal:
            self.append(handler)
            return self

    class Icon:
        def __init__(self) -> None:
            self.BalloonTipClicked, self.Click, self.shown = Signal(), Signal(), []
            self.Visible = False
            made.append(self)

        def ShowBalloonTip(self, *arguments: Any) -> None:
            self.shown.append(arguments)

        def Dispose(self) -> None:
            self.Visible = False

    made: list[Icon] = []
    names = {
        "System": {"Action": lambda work: work},
        "System.Drawing": {"SystemIcons": types.SimpleNamespace(Application="icon")},
        "System.Windows.Forms": {
            "NotifyIcon": Icon,
            "ToolTipIcon": types.SimpleNamespace(Info="info"),
        },
    }
    for name, contents in names.items():
        module = types.ModuleType(name)
        module.__dict__.update(contents)
        monkeypatch.setitem(sys.modules, name, module)
    form = types.SimpleNamespace(BeginInvoke=lambda work: work(), Icon=None)
    opened: list[bool] = []
    notice = Notice(types.SimpleNamespace(native=form), lambda: opened.append(True))
    notice.show("8 new jobs are ready.")
    notice.show("3 new jobs are ready.")
    [icon] = made
    assert [arguments[2] for arguments in icon.shown] == [
        "8 new jobs are ready.",
        "3 new jobs are ready.",
    ]
    assert icon.Visible
    icon.BalloonTipClicked[0](None, None)
    for thread in threading.enumerate():
        if thread.name == "notice":
            thread.join(5)
    assert opened == [True]
    assert not icon.Visible
    notice.remove()
    notice.remove()

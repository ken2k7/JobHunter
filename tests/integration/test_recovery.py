"""Damaged data, full disks, deleting data and the problem report (SPEC.md Sections 19.5 and 20)."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from collections import namedtuple
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
import pytest

from jobhelper.app import bin as app_bin
from jobhelper.app import main as app_main
from jobhelper.app.db import connection as db_connection
from jobhelper.app.db.connection import DatabaseUnavailableError, newest_backup, open_database
from jobhelper.app.errors import ApiError
from jobhelper.app.recovery import StartError, open_records
from jobhelper.app.services.settings import WindowPlace
from jobhelper.app.tour import fill_tour
from jobhelper.shared import space
from jobhelper.shared.exchange import AppExchange
from jobhelper.shared.logging import configure_logging, log_event, set_private_details
from jobhelper.shared.paths import AppFolders
from tests.integration.app_tools import AppUnderTest, running_app
from tests.integration.worker_tools import KEY, MemoryKeyring, memory_keyring, until

DAY = date(2026, 12, 24)
BATCH = "2026-12-26 Batch 01"
FIRST = "01 - Example Logistics - Operations Supervisor"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def root() -> Iterator[Path]:
    """As short as a real folder. The usual test folders are so deep that names are cut."""
    with TemporaryDirectory(prefix="jh", ignore_cleanup_errors=True) as folder:
        yield Path(folder)


@pytest.fixture(autouse=True)
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as fake:
        yield fake


@pytest.fixture
def app(root: Path, clock: Clock) -> Iterator[AppUnderTest]:
    """Eight jobs with their files."""
    with running_app(root, clock=clock) as made:
        fill_tour(made.state)
        made.state.files.make_waiting()
        yield made
    set_private_details(None)


def ask_chat(app: AppUnderTest, text: str, job_id: int = 1) -> None:
    with app.state.db.writing() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO chats (job_id, created_at, updated_at) VALUES (?, 'x', 'x')",
            (job_id,),
        )
        connection.execute(
            "INSERT INTO chat_messages (chat_id, role, content, state, created_at) "
            "SELECT id, 'user', ?, 'complete', 'x' FROM chats WHERE job_id = ?",
            (text, job_id),
        )


def set_status(app: AppUnderTest, status: str, job_id: int = 1) -> None:
    seen = app.client.get(f"/api/jobs/{job_id}").json()["updated_at"]
    change = {"updated_at": seen, "status_id": status}
    assert app.client.patch(f"/api/jobs/{job_id}", json=change).status_code == 200


# --- Damaged data ---


class Laptop:
    """Records with a backup of 24 December and a change after it."""

    def __init__(self, root: Path, clock: Clock) -> None:
        self.root = root
        self.folders = AppFolders(root / "app", root / "files")
        with running_app(root, clock=clock) as app:
            fill_tour(app.state)
            app.state.files.make_waiting()
            set_status(app, "applying")
            backup = app.state.db.daily_backup(DAY)
            assert backup is not None
            self.backup = backup
            set_status(app, "applied")
            app.state.tracker.finish()
        made = datetime(2026, 12, 24, 8, 30).astimezone().timestamp()
        os.utime(self.backup, (made, made))

    def damage(self) -> bytes:
        for name in ("jobhelper.db-wal", "jobhelper.db-shm"):
            (self.folders.database.parent / name).unlink(missing_ok=True)
        self.folders.database.write_bytes(b"this is not a database" * 500)
        return self.folders.database.read_bytes()


@pytest.fixture
def laptop(root: Path, clock: Clock) -> Iterator[Laptop]:
    yield Laptop(root, clock)
    set_private_details(None)


def test_the_backup_is_used_only_after_dad_agrees(laptop: Laptop) -> None:
    damaged = laptop.damage()
    asked: list[str] = []

    def no(question: str) -> bool:
        asked.append(question)
        return False

    with pytest.raises(StartError, match="Nothing was changed"):
        open_records(laptop.folders, no)
    assert laptop.folders.database.read_bytes() == damaged
    assert "24 December 2026, 08:30" in asked[0]
    assert "will be missing" in asked[0]

    db = open_records(laptop.folders, lambda _: True)
    with db.reading() as connection:
        status = connection.execute("SELECT status_id FROM jobs WHERE id = 1").fetchone()[0]
    db.close()
    assert status == "applying"
    [kept] = laptop.folders.database.parent.glob("*-damaged-*.db")
    assert kept.read_bytes() == damaged


def test_the_app_says_what_changed_until_dad_has_read_it(laptop: Laptop, clock: Clock) -> None:
    laptop.damage()
    open_records(laptop.folders, lambda _: True).close()
    with running_app(laptop.root, clock=clock) as app:
        shown = app.client.get("/api/session").json()["restored_from"]
        assert shown.startswith("2026-12-24T08:30")
        assert app.client.put("/api/settings", json={"restored_from": "x"}).status_code == 422
        assert app.client.put("/api/settings", json={"restored_from": ""}).status_code == 200
        assert app.client.get("/api/session").json()["restored_from"] is None


def test_a_newer_excel_file_is_kept_but_not_read(
    laptop: Laptop, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its job numbers could belong to other jobs after the next search."""
    laptop.damage()
    open_records(laptop.folders, lambda _: True).close()
    tracker = laptop.folders.tracker
    before = tracker.read_bytes()
    rename = Path.rename

    def open_in_excel(self: Path, target: Path) -> Path:
        raise PermissionError(13, "in use")

    with running_app(laptop.root, clock=clock) as app:
        monkeypatch.setattr(Path, "rename", open_in_excel)
        for _ in range(5):
            app.state.tracker.look()
            clock.now += timedelta(minutes=1)
        app.state.tracker.finish()
        assert tracker.read_bytes() == before, "nothing is read or written while it is open"
        monkeypatch.setattr(Path, "rename", rename)
        app.state.tracker.look()
        app.state.tracker.finish()
        assert app.client.get("/api/jobs/1").json()["status_id"] == "applying"
        assert app.state.tracker.info().state == "ready"
    [copy] = laptop.folders.files_root.glob("Job Tracker (before the backup *.xlsx")
    assert copy.read_bytes() == before
    assert tracker.read_bytes() != before
    with running_app(laptop.root, clock=clock) as app:  # Only once.
        app.state.tracker.look()
        app.state.tracker.finish()
    assert len(list(laptop.folders.files_root.glob("*.xlsx"))) == 2


def test_a_damaged_backup_is_skipped(laptop: Laptop) -> None:
    newer = laptop.backup.with_name("jobhelper-2026-12-25.db")
    newer.write_bytes(laptop.backup.read_bytes()[:5000])
    (laptop.folders.backups / "holiday.db").write_bytes(laptop.backup.read_bytes())
    assert newest_backup(laptop.folders.backups) == laptop.backup
    laptop.damage()
    laptop.backup.unlink()
    with pytest.raises(StartError, match="there is no backup"):
        open_records(laptop.folders, lambda _: pytest.fail("there is nothing to ask"))


def test_a_blocked_or_full_disk_is_not_called_damage(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(DatabaseUnavailableError):
        open_database(tmp_path, tmp_path / "backups")  # A folder is no file.

    def never(_: str) -> bool:
        pytest.fail("an older backup would lose Dad's work")

    for code, words in ((13, "no space left"), (5, "Restart the laptop"), (10, "Nothing was")):

        def fail(_: sqlite3.Connection, code: int = code) -> None:
            error = sqlite3.OperationalError("x")
            error.sqlite_errorcode = code
            raise error

        monkeypatch.setattr(db_connection, "check_integrity", fail)
        with pytest.raises(StartError, match=words):
            open_records(laptop.folders, never)


def test_a_failed_backup_does_not_stop_the_start(laptop: Laptop) -> None:
    laptop.backup.unlink()
    laptop.folders.backups.rmdir()
    laptop.folders.backups.write_text("a file where the folder should be")
    db = open_records(laptop.folders, lambda _: False)
    app_main.make_daily_backup(db, DAY)
    db.close()


# --- A full disk ---


Usage = namedtuple("Usage", "total used free")


class Disk:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.free = 50_000_000_000
        monkeypatch.setattr(space.shutil, "disk_usage", lambda _: Usage(1, 1, self.free))


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Disk:
    return Disk(monkeypatch)


def test_nothing_new_is_written_on_an_almost_full_laptop(
    root: Path, clock: Clock, disk: Disk
) -> None:
    with running_app(root, clock=clock) as app:
        fill_tour(app.state)
        disk.free = 120_000_000
        assert app.client.get("/api/session").json()["space_needed_mb"] == 380
        app.state.files.look()
        assert not app.folders.jobs.exists()
        with pytest.raises(ApiError, match="disk_full") as refused:
            app.state.requests.start("batch", None)  # type: ignore[arg-type]
        assert "380 MB" in refused.value.detail.message
        set_status(app, "applied")  # Small changes still work.
        disk.free = 1_000_000_000
        clock.now += timedelta(minutes=5)
        app.state.files.look()
        assert (app.folders.jobs / BATCH / FIRST).is_dir()
        assert app.client.get("/api/session").json()["space_needed_mb"] == 0
    set_private_details(None)


def test_a_full_disk_has_its_own_message(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = sqlite3.OperationalError("database or disk is full")
    full.sqlite_errorcode = sqlite3.SQLITE_FULL
    for error, status, code in (
        (full, 507, "disk_full"),
        (OSError(28, "No space left"), 507, "disk_full"),
        (OSError(5, "private text"), 500, "unexpected"),
        (sqlite3.OperationalError("private text"), 500, "unexpected"),
    ):

        def fail(*_: Any, error: Exception = error) -> None:
            raise error

        monkeypatch.setattr(app.state.statuses, "add", fail)
        answer = app.client.post("/api/statuses", json={"label": "x", "color": "blue"})
        assert (answer.status_code, answer.json()["error"]["code"]) == (status, code)
        assert "private text" not in answer.text


# --- Deleting chats and one job ---


def test_deleting_all_chats(app: AppUnderTest) -> None:
    ask_chat(app, "one")
    ask_chat(app, "two")
    ask_chat(app, "three", job_id=2)
    info = app.client.get("/api/data").json()
    assert (info["jobs"], info["chats"], info["questions"]) == (8, 2, 3)
    after = app.client.delete("/api/chats").json()
    assert (after["jobs"], after["chats"], after["questions"]) == (8, 0, 0)
    assert app.client.get("/api/chats/1").json()["messages"] == []


def test_deleting_a_job_shows_and_removes_exactly_its_files(app: AppUnderTest) -> None:
    app.state.tracker.finish()
    ask_chat(app, "one")
    folder = app.folders.jobs / BATCH / FIRST
    (folder / "my certificate.pdf").write_text("Dad's own")
    plan = app.client.get("/api/jobs/1/deletion").json()
    assert plan["folder"] == str(folder)
    assert plan["files"] == [
        "Cover letter - Sam Rivera - Example Logistics.docx",
        "Notes.docx",
        "Posting.txt",
        "Resume - Sam Rivera - Example Logistics.docx",
        "my certificate.pdf",
    ]
    assert (plan["more_files"], plan["questions"]) == (0, 1)
    others = sorted(p.name for p in folder.parent.iterdir() if p != folder)
    assert app.client.delete("/api/jobs/1").status_code == 200
    assert (app.bin / FIRST / "my certificate.pdf").read_text() == "Dad's own"
    assert sorted(p.name for p in folder.parent.iterdir()) == others
    assert app.client.get("/api/jobs/1").status_code == 404
    assert app.client.get("/api/jobs").json()["matching"] == 7
    app.state.tracker.finish()
    app.state.files.look()
    assert not folder.exists(), "it is not made again"
    with app.state.db.reading() as connection:
        for table in ("files", "job_events", "chats", "excel_snapshot", "document_versions"):
            query = f"SELECT COUNT(*) FROM {table} WHERE job_id = 1"
            assert connection.execute(query).fetchone()[0] == 0, table


def test_a_job_with_an_open_file_stays_complete(app: AppUnderTest) -> None:
    def in_use(_: Path) -> None:
        raise OSError("in use")

    app.state.cleanup._move_to_bin = in_use
    answer = app.client.delete("/api/jobs/1")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "file_open")
    assert app.client.get("/api/jobs/1").status_code == 200
    assert (app.folders.jobs / BATCH / FIRST / "Notes.docx").exists()


@pytest.mark.parametrize("saved", ["Jobs", f"Jobs/{BATCH}", "Original resume", "Jobs/a/b/c", None])
def test_only_the_folder_of_a_job_can_be_deleted(app: AppUnderTest, saved: str | None) -> None:
    with app.state.db.writing() as connection:
        connection.execute("UPDATE jobs SET folder_path = ? WHERE id = 1", (saved,))
    assert app.client.get("/api/jobs/1/deletion").json()["folder"] is None
    assert app.client.delete("/api/jobs/1").status_code == 200
    assert not app.bin.exists()


# --- Deleting everything ---


class FakeDesktop:
    current: FakeDesktop | None = None

    def __init__(self, address: str, place: WindowPlace | None) -> None:
        self.address = address
        self.closed = threading.Event()
        FakeDesktop.current = self

    def run(self) -> WindowPlace | None:
        assert self.closed.wait(30)
        return WindowPlace(x=1, y=1, width=1000, height=700)

    def close(self) -> None:
        self.closed.set()

    def notify(self, text: str) -> None: ...


class Bin:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        self.folder = folder
        self.in_use: set[str] = set()
        monkeypatch.setattr(app_bin, "_send", self.send)

    def send(self, path: Path) -> None:
        if path.name in self.in_use:
            raise OSError("in use")
        self.folder.mkdir(exist_ok=True)
        path.rename(self.folder / path.name)


def delete_everything(root: Path, monkeypatch: pytest.MonkeyPatch, *options: str) -> str:
    said: list[str] = []
    monkeypatch.setattr(app_main, "DesktopWindow", FakeDesktop)
    monkeypatch.setattr(app_main, "show_message", said.append)
    FakeDesktop.current = None
    codes: list[int] = []
    arguments = ["--data", str(root), *options]
    thread = threading.Thread(target=lambda: codes.append(app_main.main(arguments)))
    thread.start()
    until(lambda: FakeDesktop.current, 20)
    assert FakeDesktop.current is not None
    origin, _, token = FakeDesktop.current.address.partition("/#token=")
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=origin, headers=headers, timeout=10) as client:
        assert client.post("/api/data/delete-all", json={}).status_code == 422
        time.sleep(0.2)
        assert thread.is_alive(), "nothing happens without the confirmation"
        done = client.post("/api/data/delete-all", json={"delete_everything": True})
        assert done.status_code == 200
    thread.join(20)
    assert codes == [0]
    [text] = said
    return text


def test_deleting_everything(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch, store: MemoryKeyring
) -> None:
    used = Bin(monkeypatch, laptop.root / "bin")
    store.saved["JobHelper", "gemini"] = KEY
    store.saved["JobHelperWorker", "gemini"] = KEY
    files = laptop.folders.files_root
    (files / "family.jpg").write_text("not from this app")
    shared = laptop.root / "shared"
    shared.mkdir()
    finished, running, other = (f"{n:08d}-0000-4000-8000-000000000000" for n in (1, 2, 3))
    names = ("requests", "cancel", "acks", "status")
    with running_app(laptop.root) as app:
        app.state.connection.choose(shared)
        with app.state.db.writing() as connection:
            for request_id, ended in ((finished, "2026-12-26T00:00:00Z"), (running, None)):
                connection.execute(
                    "INSERT INTO requests (id, type, state, created_at, updated_at, finished_at) "
                    "VALUES (?, 'profile', 'imported', 'x', 'x', ?)",
                    (request_id, ended),
                )
        for request_id in (finished, running, other):
            for name in names:
                (shared / name).mkdir(exist_ok=True)
                (shared / name / f"{request_id}.json").write_text("{}")
            (shared / "results").mkdir(exist_ok=True)
            (shared / "results" / f"{request_id}.zip").write_text("zip")
        assert app.client.get("/api/data").json()["shared_files"] == 10
    text = delete_everything(laptop.root, monkeypatch)
    assert text == "All Job Helper data was deleted from this laptop."
    assert not laptop.folders.data_root.exists()
    assert [p.name for p in files.iterdir()] == ["family.jpg"]
    assert {"Jobs", "Backups", "Job Tracker.xlsx"} <= {p.name for p in used.folder.iterdir()}
    assert store.saved == {("JobHelperWorker", "gemini"): KEY}, "the worker has its own key"
    left = sorted(p.relative_to(shared).as_posix() for p in shared.rglob("*") if p.is_file())
    kept = [f"{name}/{other}.json" for name in names] + [f"results/{other}.zip"]
    assert left == sorted([*kept, f"cancel/{running}.json"]), "a running search is told to stop"


def test_what_could_not_be_deleted_is_named(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch
) -> None:
    used = Bin(monkeypatch, laptop.root / "bin")
    used.in_use.add("Jobs")
    text = delete_everything(laptop.root, monkeypatch)
    assert str(laptop.folders.jobs) in text
    assert "delete these yourself" in text
    assert laptop.folders.jobs.is_dir()
    assert not laptop.folders.data_root.exists()


def test_deleting_sample_data_keeps_the_real_key(
    root: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryKeyring
) -> None:
    Bin(monkeypatch, root / "bin")
    store.saved["JobHelper", "gemini"] = KEY
    text = delete_everything(root, monkeypatch, "--mode", "standalone", "--engine", "mock")
    assert text == "All Job Helper data was deleted from this laptop."
    assert not (root / "app").exists()
    assert store.saved


def test_the_key_goes_first(app: AppUnderTest, store: MemoryKeyring) -> None:
    app.state.close_app = lambda: pytest.fail("nothing may be deleted")
    store.saved["JobHelper", "gemini"] = KEY
    store.locked = True
    body = {"delete_everything": True}
    assert app.client.post("/api/data/delete-all", json=body).status_code == 409
    assert app.state.wipe is None


@pytest.mark.skipif(sys.platform != "win32", reason="would fill the real bin of this computer")
def test_the_real_recycle_bin(tmp_path: Path) -> None:
    folder = tmp_path / "a folder"
    folder.mkdir()
    (folder / "a file.txt").write_text("x")
    with (folder / "a file.txt").open(), pytest.raises(OSError, match=r"could not|still there"):
        app_bin.move_to_bin(folder)
    assert (folder / "a file.txt").exists()
    app_bin.move_to_bin(folder)
    assert not folder.exists()


# --- The problem report ---


def test_the_report_has_nothing_private(app: AppUnderTest) -> None:
    logger = configure_logging(app.folders.logs, "app.log")
    app.client.put("/api/settings", json={"helper_name": "Quentin"})
    seen = app.client.get("/api/jobs/1").json()["updated_at"]
    note = {"updated_at": seen, "note": "Call Zebediah about the salary"}
    app.client.patch("/api/jobs/1", json=note)
    ask_chat(app, "Why did I leave Oldcastle?")
    try:
        raise ValueError("Rivera lives in Doha")
    except ValueError as error:
        log_event("something_failed", error=error)
    log_event("exchange_file_ignored", folder="status", file="Samuels-Laptop.json")
    made = app.client.post("/api/support/report").json()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    path = app.folders.files_root / made["name"]
    assert path.read_text(encoding="utf-8-sig") == made["text"]
    assert app.selected == [path]
    text = made["text"]
    for wanted in ("Version: ", "Number of jobs: 8", "something_failed", "ValueError at"):
        assert wanted in text
    with app.state.db.reading() as connection:
        rows = connection.execute("SELECT company, title, location FROM jobs").fetchall()
    private = {str(value) for row in rows for value in row if value}
    contact = app.state.contacts.require().model_dump()
    private |= {str(value) for value in contact.values() if value and isinstance(value, str)}
    private |= {"Quentin", "Zebediah", "Oldcastle", "Rivera", "Doha", "Samuels", str(app.root)}
    private.discard("Remote")
    found = {value for value in private if value.casefold() in text.casefold()}
    assert not found


def test_conflicting_copies_are_named_in_the_log(app: AppUnderTest, tmp_path: Path) -> None:
    logger = configure_logging(tmp_path / "logs", "x.log")
    (tmp_path / "status").mkdir()
    (tmp_path / "status" / "7f3a (1).json").write_text("{}")
    AppExchange(tmp_path)._ids("status")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    assert "file=7f3a__1_.json" in (tmp_path / "logs" / "x.log").read_text()

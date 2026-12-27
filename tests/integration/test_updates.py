"""A new version with one button (SPEC.md Section 20.1). GitHub is a pretend one."""

from __future__ import annotations

import hashlib
import sys
import threading
from collections import namedtuple
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from jobhelper import __version__
from jobhelper.app import main as app_main
from jobhelper.app.companion import Companion
from jobhelper.app.services import updates
from jobhelper.app.services.updates import Installation, Updates, is_newer
from jobhelper.shared import space
from tests.integration.app_tools import AppUnderTest, running_app
from tests.integration.test_companion import PRETEND, calls
from tests.integration.test_recovery import FakeDesktop
from tests.integration.worker_tools import until

NEW = "v99.1.0"
SETUP = b"the new version " * 5000
STORE = "https://release-assets.githubusercontent.com/some/file"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class GitHub:
    """Answers like the real one: every download is sent on to another host."""

    def __init__(self) -> None:
        self.version = NEW
        self.setup = SETUP
        self.sums = f"{hashlib.sha256(SETUP).hexdigest()}  {updates.INSTALLER}\n"
        self.assets = [updates.INSTALLER, updates.SUMS]
        self.store = STORE
        self.is_offline = False
        self.status = 200
        self.asked: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        if self.is_offline:
            raise httpx.ConnectError("no internet", request=request)
        address = str(request.url)
        if address == updates.LATEST:
            assets = [{"name": name, "size": 1, "other": True} for name in self.assets]
            return httpx.Response(self.status, json={"tag_name": self.version, "assets": assets})
        place = f"{updates.DOWNLOADS}/{self.version}/"
        if address.startswith(place):
            name = address.removeprefix(place)
            return httpx.Response(302, headers={"Location": f"{self.store}/{name}?key=1"})
        if address == f"{self.store}/{updates.SUMS}?key=1":
            return httpx.Response(200, text=self.sums)
        assert address == f"{self.store}/{updates.INSTALLER}?key=1", address
        return httpx.Response(200, content=self.setup)


class Program:
    """The worker beside the app."""

    def __init__(self) -> None:
        self.can_stop = True
        self.did: list[str] = []

    def start(self) -> None:
        self.did.append("start")

    def stop(self) -> bool:
        self.did.append("stop")
        return self.can_stop


class Laptop:
    def __init__(self, app: AppUnderTest, clock: Clock) -> None:
        self.app, self.clock = app, clock
        self.github, self.program = GitHub(), Program()
        self.closed: list[bool] = []
        self.started: list[Path] = []
        self.folder = app.folders.data_root / "update"
        self.updates = self.open()

    def open(self) -> Updates:
        self.updates = self.app.state.updates = Updates(
            self.app.state.settings,
            self.program,
            self.folder,
            changed=lambda: self.app.state.events.publish("session"),
            close_app=lambda: self.closed.append(True),
            clock=self.clock,
            transport=httpx.MockTransport(self.github),
            start=self.started.append,
        )
        return self.updates

    @property
    def shown(self) -> dict[str, Any]:
        info: dict[str, Any] = self.app.client.get("/api/session").json()["update"]
        return info

    def press(self) -> dict[str, Any]:
        """The button in the notice, until the app closes or says what is wrong."""
        assert self.app.client.post("/api/settings/update").is_success
        until(lambda: self.closed or self.shown["state"] in ("ready", "none"), 20)
        return self.shown


@pytest.fixture
def laptop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Laptop]:
    monkeypatch.setattr(updates, "CLOSE_AFTER", 0.01)
    clock = Clock()
    with running_app(tmp_path, clock=clock) as app:
        one = Laptop(app, clock)
        yield one
        one.updates.close()


# --- Looking ---


@pytest.mark.parametrize(
    ("version", "newer"),
    [
        ("v99.0.0", True),
        ("99.0.0", True),
        ("v0.9.99", False),
        (f"v{__version__}", False),
        ("", False),
        ("v99.0.0-beta", False),
        ("v99.0", False),
        ("../../v99.0.0", False),
    ],
)
def test_versions_are_compared_as_numbers(version: str, newer: bool) -> None:
    assert is_newer(version) is newer


def test_a_new_version_is_shown_and_nothing_else_happens(laptop: Laptop) -> None:
    assert laptop.shown == {"state": "none", "version": None, "percent": 0, "problem": None}
    laptop.updates.look()
    assert (laptop.shown["state"], laptop.shown["version"]) == ("ready", "99.1.0")
    assert len(laptop.github.asked) == 1, "nothing is downloaded before Dad presses the button"
    assert laptop.program.did == laptop.closed == []


def test_github_learns_nothing_about_dad(laptop: Laptop) -> None:
    laptop.app.state.settings.write(helper_name="Alex")
    laptop.updates.look()
    laptop.press()
    for request in laptop.github.asked:
        assert (request.method, request.content) == ("GET", b"")
        assert request.headers["User-Agent"] == "JobHelper"
        assert set(request.headers) <= {
            *("host", "accept", "accept-encoding", "connection", "user-agent")
        }


@pytest.mark.parametrize("version", [f"v{__version__}", "v0.1.0", "nightly"])
def test_no_notice_without_a_newer_version(laptop: Laptop, version: str) -> None:
    laptop.github.version = version
    laptop.updates.look()
    assert laptop.shown["state"] == "none"


def test_a_release_that_is_still_being_made_is_not_shown(laptop: Laptop) -> None:
    laptop.github.assets = [updates.INSTALLER]
    laptop.updates.look()
    assert laptop.shown["state"] == "none"


def test_it_looks_once_a_day_also_after_a_restart(laptop: Laptop) -> None:
    laptop.updates.look()
    laptop.updates.look()
    laptop.open().look()
    assert laptop.shown["state"] == "ready", "the answer of today is remembered"
    laptop.clock.now += timedelta(hours=23)
    laptop.updates.look()
    assert len(laptop.github.asked) == 1
    laptop.clock.now += timedelta(hours=2)
    laptop.updates.look()
    assert len(laptop.github.asked) == 2


def test_without_internet_nothing_is_shown_and_it_tries_again_later(laptop: Laptop) -> None:
    laptop.github.is_offline = True
    laptop.updates.look()
    laptop.updates.look()
    assert laptop.shown["state"] == "none"
    assert len(laptop.github.asked) == 1
    laptop.github.is_offline = False
    laptop.clock.now += timedelta(hours=1)
    laptop.updates.look()
    assert laptop.shown["state"] == "ready"


def test_the_button_in_settings_looks_at_once(laptop: Laptop) -> None:
    laptop.github.version = f"v{__version__}"
    laptop.updates.look()
    laptop.github.version = NEW
    answer = laptop.app.client.post("/api/settings/update/look")
    assert answer.json()["state"] == "ready"
    laptop.github.status = 403  # GitHub was asked too often from this network.
    failed = laptop.app.client.post("/api/settings/update/look")
    assert failed.status_code == 503
    assert failed.json()["error"]["message"] == (
        "I can't look for a new version now. Check the internet and try again."
    )
    assert laptop.shown["state"] == "ready"


def test_after_the_update_the_notice_is_gone(
    laptop: Laptop, monkeypatch: pytest.MonkeyPatch
) -> None:
    laptop.updates.look()
    laptop.press()
    assert laptop.folder.exists()
    monkeypatch.setattr(updates, "__version__", "99.1.0")
    laptop.open().look()
    assert laptop.shown["state"] == "none"
    assert not laptop.folder.exists(), "the installer is deleted"


# --- Installing ---


def test_one_button_downloads_and_closes_and_then_installs(laptop: Laptop) -> None:
    laptop.updates.look()
    assert laptop.press()["state"] == "closing"
    assert laptop.program.did == ["stop"], "the search program saves its place first"
    step = laptop.updates.last_step
    assert step is not None
    assert laptop.started == [], "only when the app has closed its own files"
    assert step.run() == ""
    assert laptop.started == [laptop.folder / updates.INSTALLER]
    assert laptop.started[0].read_bytes() == SETUP


def fails(laptop: Laptop, problem: str) -> None:
    laptop.updates.look()
    shown = laptop.press()
    assert (shown["state"], shown["problem"]) == ("ready", problem)
    assert laptop.updates.last_step is None
    assert laptop.closed == []


def test_a_damaged_download_is_never_started(laptop: Laptop) -> None:
    laptop.github.setup = SETUP + b"!"
    fails(laptop, "damaged")
    assert not (laptop.folder / updates.INSTALLER).exists()
    assert laptop.program.did == []
    laptop.github.setup = SETUP
    assert laptop.press()["problem"] is None, "he can try again"


@pytest.mark.parametrize(
    "store",
    [
        "https://example.com/file",
        "http://release-assets.githubusercontent.com/file",
        "https://githubusercontent.com.example.com/file",
        "https://evilgithubusercontent.com/file",
    ],
)
def test_downloads_come_only_from_github(laptop: Laptop, store: str) -> None:
    laptop.github.store = store
    fails(laptop, "other")
    assert not [r for r in laptop.github.asked if str(r.url).startswith(store)]


def test_a_missing_checksum_stops_the_update(laptop: Laptop) -> None:
    laptop.github.sums = f"{'0' * 64}  Another.exe\n"
    fails(laptop, "other")


def test_a_file_that_is_much_too_large(laptop: Laptop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "MOST_BYTES", 1000)
    fails(laptop, "other")


def test_a_laptop_that_is_almost_full(laptop: Laptop, monkeypatch: pytest.MonkeyPatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(space.shutil, "disk_usage", lambda _: usage(10**9, 10**9, len(SETUP) * 2))
    fails(laptop, "space")
    assert laptop.program.did == []


def test_the_internet_stops_in_the_middle(laptop: Laptop) -> None:
    laptop.updates.look()
    laptop.github.is_offline = True
    fails(laptop, "network")


def test_a_search_program_that_does_not_close(laptop: Laptop) -> None:
    laptop.program.can_stop = False
    fails(laptop, "worker")
    assert laptop.program.did == ["stop", "start"], "its search goes on"


def test_a_version_that_was_taken_back_is_not_installed(laptop: Laptop) -> None:
    laptop.updates.look()
    laptop.github.version = f"v{__version__}"
    assert laptop.press()["state"] == "none"
    assert laptop.closed == []


def test_closing_the_app_ends_the_download(laptop: Laptop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "CLOSE_AFTER", 30)
    laptop.updates.look()
    assert laptop.app.client.post("/api/settings/update").is_success
    until(lambda: laptop.shown["state"] == "closing", 20)
    laptop.updates.close()
    assert laptop.updates.last_step is None
    assert laptop.program.did == [], "nothing is installed that he did not wait for"


def test_two_presses_are_one_update(laptop: Laptop) -> None:
    laptop.updates.look()
    for _ in range(3):
        laptop.app.client.post("/api/settings/update")
    until(lambda: laptop.closed, 20)
    assert laptop.program.did == ["stop"]
    assert laptop.closed == [True]


def test_an_installer_that_cannot_start(tmp_path: Path) -> None:
    program = Program()

    def refuse(_: Path) -> None:
        raise OSError("blocked by Windows")

    file = tmp_path / updates.INSTALLER
    file.write_bytes(SETUP)
    digest = hashlib.sha256(SETUP).hexdigest()
    text = Installation(file, digest, program, refuse).run()
    assert "Nothing was changed, and your data is safe." in text
    assert program.did == ["start"]
    started: list[Path] = []
    file.write_bytes(b"something else")
    assert Installation(file, digest, program, started.append).run()
    assert started == [], "a file that was changed after the check is not started"


def test_the_installer_is_started_as_a_program_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(
        updates.subprocess, "Popen", lambda command, **given: asked.append((command, given))
    )
    monkeypatch.setattr(updates.sys, "platform", "linux")
    updates.start_installer(tmp_path / updates.INSTALLER)
    [(command, given)] = asked
    assert command == [
        str(tmp_path / updates.INSTALLER),
        *("/SILENT", "/NORESTART", "/OPENAGAIN=1"),
    ]
    assert given["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


# --- Where it works ---


def test_other_apps_do_not_look(tmp_path: Path) -> None:
    """Two laptops, sample data and the source code have no button that could not work."""
    with running_app(tmp_path) as app:
        assert app.client.get("/api/session").json()["update"] is None
        for path in ("update", "update/look", "update/page"):
            assert app.client.post(f"/api/settings/{path}").status_code == 409


def test_the_download_page_is_always_the_same(laptop: Laptop) -> None:
    assert laptop.app.client.post("/api/settings/update/page").is_success
    assert laptop.app.opened == ["https://github.com/ken2k7/JobHunter#readme"]


@pytest.fixture
def whole_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[list[Path], list[str]]]:
    """Runs the app like the installed one, with a pretend worker, window and GitHub."""
    script = tmp_path / "pretend.py"
    script.write_text(PRETEND)
    command = [sys.executable, str(script), str(tmp_path)]
    github, started, said = GitHub(), [], []
    real = httpx.Client

    def client(**options: Any) -> httpx.Client:
        if "User-Agent" in options.get("headers", {}):
            options = {**options, "transport": httpx.MockTransport(github)}
            options.pop("verify", None)
        return real(**options)

    monkeypatch.setattr(updates.httpx, "Client", client)
    monkeypatch.setattr(updates, "CLOSE_AFTER", 0.01)
    monkeypatch.setattr(updates, "can_update", lambda: True)
    monkeypatch.setattr(Installation, "run", lambda step: started.append(step.file) or "")
    monkeypatch.setattr(app_main, "worker_command", lambda *, wanted: command)
    monkeypatch.setattr(app_main, "DesktopWindow", FakeDesktop)
    monkeypatch.setattr(app_main, "show_message", said.append)
    FakeDesktop.current = None

    def run(*options: str) -> tuple[list[Path], list[str]]:
        codes: list[int] = []
        arguments = ["--data", str(tmp_path / "data"), *options]
        thread = threading.Thread(target=lambda: codes.append(app_main.main(arguments)))
        thread.start()
        until(lambda: FakeDesktop.current, 20)
        assert FakeDesktop.current is not None
        origin, _, token = FakeDesktop.current.address.partition("/#token=")
        with real(base_url=origin, headers={"Authorization": f"Bearer {token}"}) as api:
            session = api.get("/api/session").json()
            if session["update"] is None:
                FakeDesktop.current.close()
            else:
                until(lambda: api.get("/api/session").json()["update"]["state"] == "ready", 20)
                assert api.post("/api/settings/update").is_success
        thread.join(30)
        assert codes == [0]
        return started, said

    return run


def test_the_whole_app_closes_and_starts_the_installer_last(
    whole_app: Callable[..., tuple[list[Path], list[str]]], tmp_path: Path
) -> None:
    started, said = whole_app()
    assert started == [tmp_path / "data" / "app" / "update" / updates.INSTALLER]
    assert said == [], "there is no message to close before the installer can work"
    assert [call[-1] for call in calls(tmp_path)][-1] == "--quit"
    assert not (tmp_path / "data" / "app" / "running.json").exists()


def test_sample_data_is_never_updated(
    whole_app: Callable[..., tuple[list[Path], list[str]]],
) -> None:
    started, said = whole_app("--mode", "standalone", "--engine", "mock")
    assert (started, said) == ([], [])


def test_only_the_installed_windows_program_can_be_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not updates.can_update()
    monkeypatch.setattr(sys, "platform", "win32")
    assert not updates.can_update()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert updates.can_update()


def test_the_real_worker_is_the_one_that_is_closed(tmp_path: Path) -> None:
    script = tmp_path / "pretend.py"
    script.write_text(PRETEND)
    companion = Companion(
        [sys.executable, str(script), str(tmp_path)], tmp_path / "exchange", tmp_path / "worker"
    )
    with running_app(tmp_path) as app:
        assert app.state.update_with(companion).info().state == "none"
        assert app.client.get("/api/session").json()["update"]["state"] == "none"

"""One copy of the app, links to a job, and the window's place (SPEC.md Sections 17.3 and 20)."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from jobhelper.app import main as app_main
from jobhelper.app.instance import (
    OPEN_PATH,
    Instance,
    RunningApp,
    is_link,
    job_from_link,
)
from jobhelper.app.main import main, read_options
from jobhelper.app.services.settings import WindowPlace
from jobhelper.app.windows import PlaceKeeper, ScreenArea, choose_place
from tests.integration.app_tools import running_app

SCREEN = ScreenArea(0, 0, 1920, 1080)
SECOND = ScreenArea(1920, 0, 1920, 1080)


# --- Links ---


@pytest.mark.parametrize(
    ("link", "job"),
    [
        ("jobhelper://job/42", 42),
        ("jobhelper://job/42/", 42),
        ("JobHelper://Job/7", 7),
        ("jobhelper:job/7", 7),
        ("jobhelper://job/", None),
        ("jobhelper://job/-1", None),
        ("jobhelper://job/1x", None),
        ("jobhelper://job/1?x=2", None),
        ("jobhelper://job/12345678901234", None),
        ("jobhelper://settings", None),
        ("jobhelper://job/../../x", None),
        ("jobhelper://job/\u0661", None),
    ],
)
def test_only_a_plain_job_number_is_read_from_a_link(link: str, job: int | None) -> None:
    assert is_link(link)
    assert job_from_link(link) == job


def test_a_link_cannot_add_options() -> None:
    """A website chooses the text of a link, and could try to break out of its quotes."""
    hostile = ["jobhelper://job/3", "--data", "\\\\evil\\share", "--mode", "standalone"]
    options = read_options(hostile)
    assert (options.open_job, options.data, options.mode) == (3, None, "dad")
    assert read_options(["--data", "x", "jobhelper://x"]).data is None


# --- One copy ---


class FakeDesktop:
    """Stands in for the real window, which needs a screen."""

    current: FakeDesktop | None = None

    def __init__(self, address: str, place: WindowPlace | None) -> None:
        self.address, self.place = address, place
        self.shown = 0
        self.closed = threading.Event()
        FakeDesktop.current = self

    def run(self) -> WindowPlace | None:
        assert self.closed.wait(30)
        return WindowPlace(x=10, y=20, width=1000, height=700)

    def show(self) -> None:
        self.shown += 1

    def choose_folder(self) -> Path | None:
        return None

    def notify(self, text: str) -> None: ...

    def open_chat(self, job_id: int, title: str, address: str) -> None: ...

    def keep_on_top(self, job_id: int, on: bool) -> bool:
        return False

    def close_chat(self, job_id: int) -> None: ...

    def close(self) -> None:
        self.closed.set()


@pytest.fixture
def fake_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeDesktop.current = None
    monkeypatch.setattr(app_main, "DesktopWindow", FakeDesktop)


def start_app(*arguments: str) -> tuple[threading.Thread, FakeDesktop]:
    thread = threading.Thread(target=main, args=(arguments,))
    thread.start()
    limit = time.monotonic() + 15
    while FakeDesktop.current is None:
        assert thread.is_alive()
        assert time.monotonic() < limit
        time.sleep(0.01)
    return thread, FakeDesktop.current


def test_a_second_start_opens_the_job_in_the_first(tmp_path: Path, fake_desktop: None) -> None:
    arguments = ["--mode", "standalone", "--engine", "mock", "--data", str(tmp_path)]
    thread, desktop = start_app(*arguments)
    try:
        origin, _, token = desktop.address.partition("/#token=")
        headers = {"Authorization": f"Bearer {token}"}
        with (
            httpx.Client(base_url=origin, headers=headers, timeout=10) as client,
            client.stream("GET", "/api/events") as stream,
        ):
            events = (line for line in stream.iter_lines() if line.startswith("data:"))
            assert "everything" in next(events)
            command = [sys.executable, "-m", "jobhelper.app.main", *arguments, "--open-job", "7"]
            second = subprocess.run(command, capture_output=True, text=True, timeout=30)
            assert (second.returncode, second.stderr) == (0, "")
            # Other news, such as "the worker is ready", can arrive before it.
            opened = next(line for line in events if '"open"' in line)
            assert opened == 'data: {"topic":"open","path":"/jobs/7"}'
        assert desktop.shown == 1
    finally:
        desktop.closed.set()
        thread.join(30)
    assert not thread.is_alive()
    assert not (tmp_path / "app" / "running.json").exists()


def test_the_window_place_is_saved_for_the_next_start(tmp_path: Path, fake_desktop: None) -> None:
    for expected in (None, WindowPlace(x=10, y=20, width=1000, height=700)):
        FakeDesktop.current = None
        thread, desktop = start_app("--data", str(tmp_path), "--open-job", "5")
        assert desktop.place == expected
        assert "/jobs/5#token=" in desktop.address
        desktop.closed.set()
        thread.join(30)
        assert not thread.is_alive()


def test_standalone_mode_runs_the_real_worker(tmp_path: Path, fake_desktop: None) -> None:
    thread, desktop = start_app("--mode", "standalone", "--engine", "mock", "--data", str(tmp_path))
    try:
        origin, _, token = desktop.address.partition("/#token=")
        headers = {"Authorization": f"Bearer {token}"}
        with httpx.Client(base_url=origin, headers=headers, timeout=10) as client:
            limit = time.monotonic() + 15
            while client.get("/api/session").json()["helper_state"] != "ready":
                assert time.monotonic() < limit
                time.sleep(0.05)
            session = client.get("/api/session").json()
            assert (session["mode"], session["sample_data"]) == ("standalone", True)
            connection = client.get("/api/settings").json()["connection"]
            assert not connection["can_change"]
    finally:
        desktop.closed.set()
        thread.join(30)
    assert not [t.name for t in threading.enumerate() if t.name in {"worker", "server"}]


def test_a_crash_does_not_block_the_next_start(tmp_path: Path) -> None:
    script = (
        "import os, sys; from pathlib import Path; from jobhelper.app.instance import Instance;"
        "i = Instance(Path(sys.argv[1])); assert i.acquire(); i.announce(1, 'x'); os._exit(9)"
    )
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=False)
    assert (tmp_path / "running.json").exists()
    instance = Instance(tmp_path)
    assert instance.acquire()
    assert not (tmp_path / "running.json").exists()
    assert not Instance(tmp_path).acquire()
    instance.release()
    assert Instance(tmp_path).acquire()


def test_a_silent_first_copy_is_reported(tmp_path: Path) -> None:
    first = Instance(tmp_path)
    assert first.acquire()
    second = Instance(tmp_path)
    assert not second.hand_over(1, seconds=0.3)
    first.announce(1, "x")  # Nothing listens on this port.
    assert not second.hand_over(1, seconds=0.3)
    first.release()


def test_the_second_token_can_only_show_a_job(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        app.access.other_tokens[OPEN_PATH] = "small"
        outside = app.new_client(Authorization="Bearer small")
        assert outside.post(OPEN_PATH, json={"job_id": None}).status_code == 200
        assert outside.get("/api/session").status_code == 401
        assert app.client.post(OPEN_PATH, json={}).status_code == 401
        for wrong in ({"job_id": "../x"}, {"job_id": "http://evil.example"}):
            assert outside.post(OPEN_PATH, json=wrong).status_code == 422


def test_the_running_file_holds_no_app_token(tmp_path: Path) -> None:
    instance = Instance(tmp_path)
    instance.acquire()
    instance.announce(5000, "small")
    saved = RunningApp.model_validate_json((tmp_path / "running.json").read_bytes())
    assert (saved.port, saved.token) == (5000, "small")
    instance.release()


async def test_a_job_link_waits_until_the_window_has_loaded(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        app.state.events.publish("open", "/jobs/3")
        stream = app.state.events.listen()
        assert (await anext(stream)).topic == "everything"
        assert (await anext(stream)).path == "/jobs/3"
        await stream.aclose()
        again = app.state.events.listen()
        await anext(again)
        app.state.events.publish("profile")
        assert (await anext(again)).topic == "profile"  # Not the old link again.
        await again.aclose()


# --- Size and position ---


def place(x: int, y: int, width: int = 1280, height: int = 820, **more: Any) -> WindowPlace:
    return WindowPlace(x=x, y=y, width=width, height=height, **more)


@pytest.mark.parametrize(
    ("saved", "screens", "expected"),
    [
        (None, [SCREEN], None),
        (place(100, 50), [SCREEN], place(100, 50)),
        (place(2100, 50), [SCREEN, SECOND], place(2100, 50)),
        (place(2100, 50), [SCREEN], None),  # The second monitor was removed.
        (place(-1270, 50), [SCREEN], None),
        (place(-8, -8, maximized=True), [SCREEN], place(-8, -8, maximized=True)),
        (place(100, 1075), [SCREEN], None),  # The title bar is below the screen.
        (place(100, -500), [SCREEN], None),
        (place(0, 0, 400, 300), [SCREEN], place(0, 0, 960, 640)),
        (place(0, 0, 3000, 2000), [SCREEN], place(0, 0, 1920, 1080)),
        (place(0, 0), [], None),
    ],
)
def test_the_window_always_opens_where_dad_can_reach_it(
    saved: WindowPlace | None, screens: list[ScreenArea], expected: WindowPlace | None
) -> None:
    assert choose_place(saved, screens) == expected


def test_a_maximized_or_minimized_window_keeps_its_normal_place() -> None:
    keeper = PlaceKeeper(None)
    assert keeper.result() is None
    keeper.seen(100, 50, 1200, 800)
    keeper.changed_state(maximized=True)
    keeper.seen(-8, -8, 1936, 1056)
    assert keeper.result() == place(100, 50, 1200, 800, maximized=True)
    keeper.seen(-32000, -32000, 160, 28)
    keeper.changed_state(minimized=True)
    assert keeper.result() == place(100, 50, 1200, 800, maximized=True)
    keeper.changed_state()
    keeper.seen(300, 60, 1100, 700)
    keeper.seen(-32000, -32000, 160, 28)  # Sometimes this comes before "minimized".
    assert keeper.result() == place(300, 60, 1100, 700)

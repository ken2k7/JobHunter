"""The local server and its access checks (SPEC.md Sections 16 and 19.3)."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from jobhelper.app import openapi
from jobhelper.app.errors import ApiError
from jobhelper.app.events import WAITING_EVENTS, EventHub
from jobhelper.app.main import choose_folders, main
from jobhelper.app.security import MAX_BODY_BYTES, new_token
from jobhelper.app.server import LocalServer
from jobhelper.app.state import AppState
from jobhelper.shared.logging import configure_logging
from tests.integration.app_tools import ADDRESS, AppUnderTest, running_app


@pytest.fixture
def app(tmp_path: Path) -> Iterator[AppUnderTest]:
    with running_app(tmp_path) as running:
        yield running


def code(response: httpx.Response) -> str:
    body = response.json()["error"]
    assert set(body) == {"code", "message", "retryable", "fields"}
    assert body["message"]
    return str(body["code"])


# --- Who may ask ---


def all_routes(app: AppUnderTest) -> list[tuple[str, str]]:
    found = [
        (method.upper(), path.replace("{", "").replace("}", ""))
        for path, methods in app.api.openapi()["paths"].items()
        for method in methods
    ]
    assert len(found) >= 6
    return found


def test_every_route_needs_the_token(app: AppUnderTest) -> None:
    clients = [
        app.new_client(),
        app.new_client(Authorization=f"Bearer {new_token()}"),
        app.new_client(Authorization=app.access.token),
        app.new_client(Authorization=f"Basic {app.access.token}"),
        app.new_client(Authorization="Bearer "),
    ]
    for method, path in all_routes(app):
        for client in clients:
            response = client.request(method, path)
            if path == "/api/health":
                assert response.json() == {"ok": True}
            else:  # 401 also proves that the check runs before the address is looked up.
                assert (response.status_code, code(response)) == (401, "not_signed_in"), path


@pytest.mark.parametrize("path", ["/api", "/api/", "/api/unknown", "/%61pi/session"])
def test_unknown_api_addresses_do_not_answer_without_a_token(app: AppUnderTest, path: str) -> None:
    assert app.new_client().get(path).status_code == 401


def test_strange_characters_in_the_token_are_only_wrong(app: AppUnderTest) -> None:
    headers = [(b"authorization", b"Bearer \xe9\xff")]
    assert app.new_client().get("/api/session", headers=headers).status_code == 401  # type: ignore[arg-type]


def test_the_token_is_not_accepted_in_the_address(app: AppUnderTest) -> None:
    response = app.new_client().get(f"/api/session?token={app.access.token}")
    assert response.status_code == 401


@pytest.mark.parametrize(
    "host", ["evil.example", "localhost:54321", "127.0.0.1", "127.0.0.1:1", "127.0.0.1.nip.io", ""]
)
@pytest.mark.parametrize("path", ["/api/session", "/api/health", "/"])
def test_a_wrong_host_is_refused_even_with_the_token(
    app: AppUnderTest, host: str, path: str
) -> None:
    response = app.client.get(path, headers={"Host": host})
    assert (response.status_code, code(response)) == (400, "wrong_host")


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:9", ""])
def test_another_website_is_refused_even_with_the_token(app: AppUnderTest, origin: str) -> None:
    response = app.client.put(
        "/api/settings", json={"text_size": "normal"}, headers={"Origin": origin}
    )
    assert (response.status_code, code(response)) == (403, "wrong_origin")
    assert app.state.settings.read().text_size == "large"


def test_our_own_page_is_allowed(app: AppUnderTest) -> None:
    assert app.client.get("/api/session", headers={"Origin": ADDRESS}).status_code == 200


def test_other_websites_get_no_permission_to_ask(app: AppUnderTest) -> None:
    response = app.client.options(
        "/api/session",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 403
    assert not [name for name in response.headers if name.startswith("access-control")]


def test_every_answer_has_the_security_headers(app: AppUnderTest) -> None:
    for response in (
        app.client.get("/"),
        app.client.get("/assets/app.js"),
        app.client.get("/api/session"),
        app.new_client().get("/api/session"),
        app.client.get("/api/unknown"),
    ):
        policy = response.headers["content-security-policy"]
        assert "default-src 'none'" in policy
        assert "script-src 'self';" in policy
        assert "unsafe" not in policy
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
        assert "server" not in response.headers


def test_a_very_large_request_is_stopped(app: AppUnderTest) -> None:
    response = app.client.put("/api/settings", content=b"x" * (MAX_BODY_BYTES + 1))
    assert (response.status_code, code(response)) == (413, "too_large")


def test_tokens_are_long_and_always_new() -> None:
    tokens = {new_token() for _ in range(50)}
    assert len(tokens) == 50
    assert min(map(len, tokens)) >= 43  # 32 random bytes.


def test_the_token_is_never_shown_by_accident(app: AppUnderTest) -> None:
    assert app.access.token not in repr(app.access)


# --- Errors ---


def test_errors_never_repeat_the_value(app: AppUnderTest, caplog: Any) -> None:
    response = app.client.put(
        "/api/settings", json={"text_size": "sam@example.com", "exchange_folder": "/etc"}
    )
    assert (response.status_code, code(response)) == (422, "invalid_input")
    fields = {f["path"]: f["problem"] for f in response.json()["error"]["fields"]}
    assert fields == {"text_size": "literal_error", "exchange_folder": "extra_forbidden"}
    assert "sam@example.com" not in response.text + caplog.text


def test_an_unexpected_error_is_logged_without_its_text(
    app: AppUnderTest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = configure_logging(tmp_path / "logs", "app.log")

    def broken() -> None:
        raise ValueError("Sam Rivera earned 9000")

    monkeypatch.setattr(app.state.connection, "state", broken)
    response = app.client.get("/api/session")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    logging.getLogger("jobhelper").propagate = True
    assert (response.status_code, code(response)) == (500, "unexpected")
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "ValueError" in log
    assert "9000" not in log + response.text


@pytest.mark.parametrize("path", ["/docs", "/openapi.json", "/redoc"])
def test_developer_pages_are_off(app: AppUnderTest, path: str) -> None:
    response = app.client.get(path)
    assert "swagger" not in response.text.lower()
    assert "operationId" not in response.text


# --- Interface files ---


def test_screens_open_the_interface_and_missing_files_do_not(app: AppUnderTest) -> None:
    client = app.new_client()
    for path in ("/", "/jobs/12", "/profile/contact"):
        assert "Job Helper" in client.get(path).text
    assert client.get("/assets/app.js").text == "1"
    assert client.get("/assets/missing.js").status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/..%5csecret.txt"],
)
def test_no_other_file_can_be_read(app: AppUnderTest, path: str) -> None:
    (app.root / "secret.txt").write_text("private", encoding="utf-8")
    assert "private" not in app.client.get(path).text


# --- Session and settings ---


def test_a_new_app_starts_with_setup_and_large_text(app: AppUnderTest) -> None:
    assert app.client.get("/api/session").json() == {
        "version": "0.10.0",
        "mode": "dad",
        "sample_data": False,
        "setup_step": "welcome",
        "setup_complete": False,
        "text_size": "large",
        "helper_name": "",
        "helper_state": "not_connected",
        "helper_here": False,
        "can_make_pdf": False,
        "claude": None,
        "chat_ready": False,
        "has_window": False,
        "space_needed_mb": 0,
        "restored_from": None,
        "update": None,
    }


def test_settings_change_one_at_a_time_and_stay(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        app.client.put("/api/settings", json={"text_size": "extra_large"})
        app.client.put("/api/settings", json={"helper_name": "  Alex  "})
    with running_app(tmp_path) as app:
        saved = app.client.get("/api/settings").json()
        assert (saved["text_size"], saved["helper_name"]) == ("extra_large", "Alex")
        assert saved["files_folder"] == str(tmp_path / "files")


def test_a_damaged_setting_does_not_stop_the_app(app: AppUnderTest) -> None:
    app.state.settings.write(helper_name="Alex")
    with app.state.db.writing() as db:
        db.execute("INSERT INTO settings VALUES ('text_size', '\"huge\"', 'x')")
    assert app.state.settings.read().text_size == "large"
    assert app.state.settings.read().helper_name == "Alex"


@pytest.mark.parametrize(
    ("heartbeat", "expected"),
    [
        ({}, "ready"),
        ({"state": "running"}, "working"),
        ({"state": "paused"}, "needs_help"),
        ({"engine_ready": False}, "needs_help"),
        ({"at": "2020-01-01T00:00:00Z"}, "off"),
        ({"online": False}, "off"),
    ],
)
def test_the_helper_laptop_state(app: AppUnderTest, heartbeat: Any, expected: str) -> None:
    app.connect_folder(**heartbeat)
    assert app.client.get("/api/session").json()["helper_state"] == expected


def test_a_missing_or_newer_shared_folder_is_explained(app: AppUnderTest) -> None:
    folder = app.connect_folder()
    test = app.client.post("/api/settings/test-connections").json()["exchange"]
    assert test == {
        "state": "ready",
        "folder": str(folder),
        "folder_works": True,
        "folder_known": True,
        "can_change": True,
    }
    assert not list(folder.glob(".*.tmp"))
    (folder / "protocol.json").write_text('{"protocol_version": 2}', encoding="utf-8")
    assert app.state.connection.state() == "update_needed"
    folder.rename(folder.with_name("moved"))
    test = app.client.post("/api/settings/test-connections").json()["exchange"]
    assert (test["state"], test["folder_works"]) == ("folder_missing", False)


def test_a_folder_without_write_access_is_not_accepted(app: AppUnderTest, tmp_path: Path) -> None:
    with pytest.raises(ApiError, match="folder_not_writable"):
        app.state.connection.choose(tmp_path / "missing")
    assert app.state.settings.read().exchange_folder == ""


# --- Database access from several threads ---


def test_many_threads_can_save_at_once(app: AppUnderTest) -> None:
    errors: list[Exception] = []

    def save(number: int) -> None:
        try:
            for _ in range(5):
                app.state.settings.write(helper_name=f"Name {number}")
        except sqlite3.Error as error:
            errors.append(error)

    threads = [threading.Thread(target=save, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []


# --- Live events ---


async def test_events_reach_every_window_from_any_thread() -> None:
    hub = EventHub()
    first, second = hub.listen(), hub.listen()
    assert [(await anext(s)).topic for s in (first, second)] == ["everything"] * 2
    await asyncio.to_thread(hub.publish, "open", "/jobs/7")
    for stream in (first, second):
        event = await anext(stream)
        assert (event.topic, event.path) == ("open", "/jobs/7")
    hub.close()
    assert [event async for event in first] == []
    await second.aclose()
    assert hub.listeners == 0


async def test_a_stuck_window_does_not_fill_the_memory() -> None:
    hub = EventHub()
    stream = hub.listen()
    await anext(stream)
    for _ in range(WAITING_EVENTS + 20):
        hub.publish("employers")
    await asyncio.sleep(0)
    hub.close()
    topics = [event.topic async for event in stream]
    assert topics[0] == "everything"
    assert len(topics) <= WAITING_EVENTS


def test_the_real_server_listens_only_on_this_computer(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        server = LocalServer(app.state, app.interface)
        server.start()
        try:
            assert server._socket.getsockname()[0] == "127.0.0.1"
            assert server.address().startswith(f"http://127.0.0.1:{server.access.port}/#token=")
            headers = {"Authorization": f"Bearer {server.access.token}"}
            with httpx.Client(base_url=server.access.origin, headers=headers, timeout=5) as client:
                assert client.get("/api/health").json() == {"ok": True}
                with client.stream("GET", "/api/events") as stream:
                    assert stream.headers["content-type"].startswith("text/event-stream")
                    lines = (line for line in stream.iter_lines() if line.startswith("data:"))
                    assert json.loads(next(lines)[5:]) == {"topic": "everything", "path": None}
                    app.state.events.publish("profile")
                    assert json.loads(next(lines)[5:])["topic"] == "profile"
                    server.stop()  # An open window must not keep the server alive.
                    assert list(lines) == []
        finally:
            server.stop()
        assert not server._thread.is_alive()
        with socket.socket() as test, pytest.raises(OSError, match="refused"):
            test.connect(("127.0.0.1", server.access.port))


# --- Starting ---


def test_sample_data_never_uses_dads_folders(tmp_path: Path) -> None:
    real, sample = choose_folders(None, sample=False), choose_folders(None, sample=True)
    assert real.data_root != sample.data_root
    assert not sample.files_root.is_relative_to(real.files_root)
    assert sample.files_root.is_relative_to(sample.data_root.parent)
    assert choose_folders(tmp_path, sample=False).database.is_relative_to(tmp_path)


def test_sample_data_is_refused_in_dads_mode(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--engine", "mock"]) == 2
    assert "standalone" in capsys.readouterr().err


def test_the_typescript_types_are_up_to_date() -> None:
    """If this fails, run: npm --prefix ui run api"""
    assert openapi.target().read_text(encoding="utf-8") == openapi.describe_api()


def test_the_app_never_loads_worker_libraries(tmp_path: Path) -> None:
    """Dad's installer leaves them out (Section 4.2)."""
    import subprocess
    import sys

    script = (
        "import sys, jobhelper.app.main;"
        "print([m for m in sys.modules if m.split('.')[0] in "
        "{'jobspy', 'pandas', 'playwright', 'trafilatura', 'bs4', 'extruct'}"
        " or m.startswith('jobhelper.worker')])"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert result.stdout.strip() == "[]", result.stderr


def test_state_starts_without_private_data(app: AppUnderTest) -> None:
    assert isinstance(app.state, AppState)
    assert app.client.get("/api/settings").json()["connection"]["folder"] is None


def test_only_the_apps_own_styles_are_allowed(tmp_path: Path) -> None:
    """Dialogs add one style themselves. It needs a value that changes with every start."""
    with running_app(tmp_path) as app:
        (app.interface / "index.html").write_text('content="__STYLE_NONCE__"', encoding="utf-8")
        page = app.new_client().get("/jobs/4")
        nonce = app.access.style_nonce
        assert page.text == f'content="{nonce}"'
        assert app.new_client().get("/index.html").text == page.text
        policy = page.headers["content-security-policy"]
        assert f"style-src 'self' 'nonce-{nonce}';" in policy
        assert "script-src 'self';" in policy
        assert "unsafe" not in policy
        assert nonce not in (app.access.token, "")

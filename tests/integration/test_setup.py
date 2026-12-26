"""The key of the chat, the connection test and ``jobhelper doctor``."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from jobhelper.app import checks as app_checks
from jobhelper.app import main as app_main
from jobhelper.app import windows
from jobhelper.shared.config import load_app_config
from jobhelper.shared.engines import gemini
from jobhelper.shared.engines.base import EngineError, EngineErrorCode
from jobhelper.shared.engines.gemini import GeminiChat
from jobhelper.shared.exchange import WorkerExchange
from jobhelper.shared.models import Heartbeat, utc_now
from jobhelper.shared.paths import AppFolders
from tests.integration.app_tools import AppUnderTest, running_app
from tests.integration.worker_tools import KEY, MemoryKeyring, memory_keyring

MODEL = "gemini-4-hydrogen"


@pytest.fixture
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as fake:
        yield fake


@pytest.fixture
def app(tmp_path: Path, store: MemoryKeyring) -> Iterator[AppUnderTest]:
    prices = load_app_config(tmp_path / "none.toml").gemini
    with running_app(tmp_path, gemini=prices) as running:
        yield running


class Google:
    """Answers the only question that the test asks."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.models = [MODEL, "gemini-3.5-flash-lite", "gemini-without-a-price"]
        self.error: EngineErrorCode | None = None
        self.keys: list[str] = []
        monkeypatch.setattr(gemini, "list_models", self._list)

    async def _list(self, api_key: str) -> list[str]:
        self.keys.append(api_key)
        if self.error:
            raise EngineError(self.error, "private text")
        return self.models


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Google:
    return Google(monkeypatch)


def save_key(app: AppUnderTest, key: str = KEY) -> Any:
    return app.client.post("/api/settings/gemini-key", json={"key": key})


# --- The key ---


def test_a_key_connects_the_chat_and_is_never_returned(
    app: AppUnderTest, store: MemoryKeyring
) -> None:
    assert app.client.get("/api/session").json()["chat_ready"] is False
    assert app.state.chat_engine() is None
    answer = save_key(app, f"  {KEY}\n")
    assert answer.status_code == 200
    assert answer.json()["chat"]["key_saved"] is True
    assert store.saved == {("JobHelper", "gemini"): KEY}
    assert app.client.get("/api/session").json()["chat_ready"] is True
    assert isinstance(app.state.chat_engine(), GeminiChat)
    for path in ("settings", "session", "spend", "excel"):
        assert KEY not in app.client.get(f"/api/{path}").text
    assert app.client.delete("/api/settings/gemini-key").json()["chat"]["key_saved"] is False
    assert store.saved == {}
    assert app.state.chat_engine() is None


def test_a_key_is_never_in_a_file_or_an_error(app: AppUnderTest) -> None:
    broken = f"{KEY} {KEY}"
    for key in (broken, "short", KEY + "x" * 400):
        refused = save_key(app, key)
        assert refused.status_code == 422
        assert key not in refused.text
    save_key(app)
    for path in app.root.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path.name


def test_a_locked_password_store(app: AppUnderTest, store: MemoryKeyring) -> None:
    store.locked = True
    assert save_key(app).status_code == 422
    assert app.client.get("/api/session").json()["chat_ready"] is False
    store.locked = False
    store.saved["JobHelper", "gemini"] = KEY
    assert app.client.get("/api/session").json()["chat_ready"] is True, "it looks again"


def test_sample_data_never_touches_the_real_key(
    tmp_path: Path, store: MemoryKeyring, google: Google
) -> None:
    store.saved["JobHelper", "gemini"] = KEY
    with running_app(tmp_path, sample_data=True) as app:
        assert app.client.get("/api/settings").json()["chat"]["key_saved"] is False
        assert save_key(app).status_code == 409
        assert app.client.delete("/api/settings/gemini-key").status_code == 409
        assert app.client.post("/api/settings/test-connections").json()["chat"] is None
        assert not isinstance(app.state.chat_engine(), GeminiChat)
    assert store.saved == {("JobHelper", "gemini"): KEY}
    assert google.keys == []


def test_the_chosen_model_is_used(app: AppUnderTest) -> None:
    save_key(app)
    app.client.put("/api/settings", json={"chat_model": "gemini-3.5-flash-lite"})
    engine = app.state.chat_engine()
    assert isinstance(engine, GeminiChat)
    assert engine._model == "gemini-3.5-flash-lite"


# --- Test connection ---


def check(app: AppUnderTest, only: str = "") -> Any:
    query = f"?only={only}" if only else ""
    answer = app.client.post(f"/api/settings/test-connections{query}")
    assert answer.status_code == 200
    return answer.json()


def test_the_connection_test(app: AppUnderTest, google: Google) -> None:
    assert check(app)["chat"] is None, "there is no key"
    assert google.keys == []
    save_key(app)
    found = check(app)
    assert found["exchange"]["state"] == "not_connected"
    assert found["chat"]["ready"] is True
    assert google.keys == [KEY]
    assert check(app, "exchange")["chat"] is None
    assert google.keys == [KEY], "the folder test does not need Google"
    assert check(app, "chat")["exchange"] is None


def test_a_model_that_is_gone_shows_the_choices(app: AppUnderTest, google: Google) -> None:
    save_key(app)
    google.models.remove(MODEL)
    found = check(app)["chat"]
    assert found == {
        "ready": False,
        "code": "unknown",
        "model_missing": True,
        "models": ["gemini-3.5-flash-lite"],  # Not the one whose price nobody knows.
    }


def test_a_key_that_google_refuses(app: AppUnderTest, google: Google) -> None:
    save_key(app)
    google.error = "not_signed_in"
    found = check(app)["chat"]
    assert (found["ready"], found["code"]) == (False, "not_signed_in")
    assert "private text" not in str(found)


# --- jobhelper doctor ---


class Laptop:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.folders = AppFolders(root / "app", root / "files")
        monkeypatch.setattr(app_checks, "has_webview", lambda: True)

    def doctor(self, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, str]]:
        code = app_main.main(["doctor", "--data", str(self.root)])
        lines = [line.split(": ", 1) for line in capsys.readouterr().out.splitlines()]
        return code, {name[5:]: f"{name[:4].strip()} {text}" for name, text in lines}


@pytest.fixture
def laptop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryKeyring) -> Laptop:
    # The interface is built in its own step, so these tests do not need it.
    built = [path for path in app_checks._files() if path.name != "index.html"]
    monkeypatch.setattr(app_checks, "_files", lambda: built)
    return Laptop(tmp_path, monkeypatch)


def test_doctor_before_the_first_start(laptop: Laptop, capsys: pytest.CaptureFixture[str]) -> None:
    code, found = laptop.doctor(capsys)
    assert code == 0
    assert found["Your data"].startswith("NOTE Nothing is saved yet")
    assert not laptop.folders.database.exists(), "it only looks"


def test_doctor_names_a_fix_for_everything_that_is_missing(
    laptop: Laptop,
    capsys: pytest.CaptureFixture[str],
    google: Google,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = laptop.root / "shared"
    shared.mkdir()
    with running_app(laptop.root) as app:
        code, found = laptop.doctor(capsys)
        assert code == 1
        assert found["Shared folder"].startswith("FIX Open Settings")
        assert found["AI chat"].startswith("NOTE No key is saved")
        assert "PDF" in found["Microsoft Word"] or found["Microsoft Word"] == "OK Installed."

        app.state.connection.choose(shared)
        save_key(app)
        code, found = laptop.doctor(capsys)
        assert code == 0
        assert found["Shared folder"].startswith("NOTE The Helper's laptop has not answered")
        assert found["AI chat"] == f"OK The key works with {MODEL}."

        google.error = "not_signed_in"
        assert laptop.doctor(capsys)[1]["AI chat"].startswith("FIX Google does not accept")
        google.error = None
        google.models.remove(MODEL)
        assert "gemini-3.5-flash-lite" in laptop.doctor(capsys)[1]["AI chat"]

        shared.rmdir()
        assert "cannot be found" in laptop.doctor(capsys)[1]["Shared folder"]
    monkeypatch.setattr(app_checks, "has_webview", lambda: False)
    laptop.folders.database.write_bytes(b"damaged" * 1000)
    code, found = laptop.doctor(capsys)
    assert code == 1
    assert "WebView2" in found["Window"]
    assert found["Your data"].startswith("FIX")


def test_a_ready_helper(laptop: Laptop, capsys: pytest.CaptureFixture[str]) -> None:
    shared = laptop.root / "shared"
    shared.mkdir()
    with running_app(laptop.root) as app:
        app.state.connection.choose(shared)
        exchange = WorkerExchange(shared)
        exchange.set_up()
        beat = Heartbeat(
            worker_version="1", at=utc_now(), state="idle", engine="codex", engine_ready=True
        )
        exchange.write_heartbeat(beat)
        assert laptop.doctor(capsys)[1]["Shared folder"] == "OK The Helper's laptop is ready."


def test_every_state_has_words() -> None:
    codes = EngineErrorCode.__args__  # type: ignore[attr-defined]
    assert set(app_checks._CHAT) <= set(codes)


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a registry")
def test_webview_is_found_on_windows() -> None:
    assert windows.has_webview() is True

"""The browser, the engines and the setup checks behind ``doctor`` and "Test connection"."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jobhelper import __version__
from jobhelper.shared import space
from jobhelper.shared.checks import Check, all_right, report
from jobhelper.shared.config import ConfigError, WorkerConfig, load_worker_config
from jobhelper.shared.engines.base import AITask, CancelToken, EngineHealth
from jobhelper.shared.engines.gemini import GeminiEngine
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker import build, checks, keys
from jobhelper.worker.checks import run_checks
from jobhelper.worker.instance import Instance
from jobhelper.worker.main import main
from jobhelper.worker.verify import browser
from tests.claude_tools import PretendClaude
from tests.integration.worker_tools import KEY, FakeEngine, MemoryKeyring, memory_keyring


@pytest.fixture
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as fake:
        yield fake


# --- The browser ---


def pretend_installed(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    monkeypatch.setenv("PROGRAMFILES", "/Programs")
    monkeypatch.setattr(Path, "is_file", lambda self: any(name in str(self) for name in names))


def test_edge_first_then_chrome_then_none(monkeypatch: pytest.MonkeyPatch) -> None:
    for names, channel in (
        (("Edge", "Chrome"), "msedge"),
        (("Chrome",), "chrome"),
        ((), None),
    ):
        pretend_installed(monkeypatch, *names)
        assert browser.installed_channel() == channel
        found = browser.installed_browser()
        assert (found.channel if found else None) == channel


def test_real_searches_also_work_without_a_browser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pretend_installed(monkeypatch)
    config = WorkerConfig.model_validate({"engine": {"name": "codex"}})
    services = build.make_services(config, WorkerFolders(tmp_path))
    assert services.web._browser is None  # type: ignore[attr-defined]


# --- Checks ---


class Computer:
    """A computer where everything is right, until a test breaks one thing."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.shared = root / "shared"
        self.shared.mkdir()
        self.folders = WorkerFolders(root / "worker")
        self.engine = FakeEngine("codex")
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(build, "make_engine", lambda config, folders: self.engine)
        monkeypatch.setattr(checks, "installed_channel", lambda: "msedge")
        self.free(50)

    def free(self, gigabytes: float) -> None:
        usage = SimpleNamespace(free=int(gigabytes * 1_000_000_000))
        self.monkeypatch.setattr(space.shutil, "disk_usage", lambda _: usage)

    def broken(self, code: Any, detail: str = "") -> None:
        self.engine.health = EngineHealth(ready=False, code=code, detail=detail)

    async def check(self, **changes: Any) -> dict[str, Check]:
        chosen = {"engine": {"name": "codex"}, "exchange_folder": str(self.shared), **changes}
        config = load_worker_config(self.folders.config, chosen)
        return {check.name: check for check in await run_checks(config, self.folders)}


@pytest.fixture
def computer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Computer:
    return Computer(tmp_path, monkeypatch)


async def test_a_good_setup_has_nothing_to_fix(computer: Computer) -> None:
    found = await computer.check()
    assert {check.state for check in found.values()} == {"ok"}
    assert all_right(list(found.values()))
    assert list(computer.shared.iterdir()) == [], "the test file is deleted again"
    lines = report(list(found.values())).splitlines()
    assert len(lines) == len(found)
    assert all(line.startswith("OK   ") for line in lines)


async def test_no_shared_folder(computer: Computer) -> None:
    found = await computer.check(exchange_folder="")
    assert found["Shared folder"].state == "problem"
    assert "Choose folder" in found["Shared folder"].text
    sample = await computer.check(exchange_folder="", engine={"name": "mock"})
    assert sample["Shared folder"].state == "note"


async def test_a_shared_folder_that_is_gone(computer: Computer) -> None:
    gone = computer.shared / "gone"
    found = await computer.check(exchange_folder=str(gone))
    assert found["Shared folder"].state == "problem"
    assert str(gone) in found["Shared folder"].text
    assert not gone.exists()


async def test_a_shared_folder_that_cannot_be_written(computer: Computer) -> None:
    def refuse(self: Path, target: Path) -> Path:
        raise PermissionError

    computer.monkeypatch.setattr(Path, "replace", refuse)
    found = await computer.check()
    assert found["Saving files"].state == "problem"
    assert list(computer.shared.iterdir()) == []


async def test_a_shared_folder_of_a_newer_version(computer: Computer) -> None:
    (computer.shared / "protocol.json").write_text('{"protocol_version": 2}')
    found = await computer.check()
    assert found["Version of the shared folder"].state == "problem"


async def test_files_that_are_only_online(computer: Computer) -> None:
    (computer.shared / "requests").mkdir()
    (computer.shared / "requests" / "a.json").write_text("{}")
    computer.monkeypatch.setattr(checks, "is_only_in_cloud", lambda path: path.name == "a.json")
    found = await computer.check()
    assert found["Offline copy"].state == "note"
    assert "online only" in found["Offline copy"].text


def test_a_normal_file_is_not_only_online(tmp_path: Path) -> None:
    file = tmp_path / "a"
    file.write_text("x")
    assert not checks.is_only_in_cloud(file)
    assert not checks.is_only_in_cloud(tmp_path / "gone")


async def test_codex_is_not_installed(computer: Computer) -> None:
    computer.broken("not_installed")
    found = await computer.check()
    command = "chatgpt.com/codex/install.ps1" if sys.platform == "win32" else "brew install"
    assert command in found["Codex program"].text
    assert {found["Codex program"].state, found["Codex sign-in"].state} == {"problem"}


async def test_codex_is_not_signed_in(computer: Computer) -> None:
    computer.broken("not_signed_in")
    found = await computer.check()
    assert found["Codex program"].state == "ok"
    assert found["Codex sign-in"].state == "problem"
    assert '"codex login"' in found["Codex sign-in"].text


async def test_claude_is_connected_in_dads_app(computer: Computer) -> None:
    claude = {"name": "claude"}
    found = await computer.check(engine=claude)
    assert {found["Claude program"].state, found["Claude sign-in"].state} == {"ok"}
    for code in ("not_installed", "not_signed_in"):
        computer.broken(code)
        assert "Connect Claude" in " ".join(
            check.text for check in (await computer.check(engine=claude)).values()
        )
    computer.broken("usage_exhausted")
    assert "by itself" in (await computer.check(engine=claude))["Claude sign-in"].text


async def test_codex_is_only_a_note_for_sample_data(computer: Computer) -> None:
    computer.broken("not_signed_in")
    found = await computer.check(engine={"name": "mock"})
    assert found["AI"].state == found["Codex sign-in"].state == "note"
    assert all_right(list(found.values()))


async def test_an_engine_that_fails_or_hangs(computer: Computer) -> None:
    async def fail() -> EngineHealth:
        raise RuntimeError("private text")

    computer.engine.check = fail  # type: ignore[method-assign]
    found = await computer.check()
    assert found["Codex sign-in"].state == "problem"
    assert "private text" not in found["Codex sign-in"].text


async def test_gemini_needs_a_key_and_a_limit(computer: Computer, store: MemoryKeyring) -> None:
    def not_yet(config: WorkerConfig, folders: WorkerFolders) -> Any:
        raise ConfigError("not part of this version")

    found = await computer.check(engine={"name": "gemini"})
    assert {found["Gemini key"].state, found["Gemini monthly limit"].state} == {"problem"}
    assert "0 QAR" in found["Gemini monthly limit"].text
    assert "Gemini" not in found, "it is not asked before it may cost money"
    keys.save_gemini_key(KEY)
    ready = {"engine": {"name": "gemini"}, "gemini": {"stop_qar": 5}}
    found = await computer.check(**ready)
    assert {found[name].state for name in ("Gemini key", "Gemini monthly limit", "Gemini")} == {
        "ok"
    }
    computer.monkeypatch.setattr(build, "make_engine", not_yet)
    found = await computer.check(**ready)
    assert found["Gemini"] == Check("Gemini", "problem", "not part of this version")


async def test_no_browser_is_only_a_note(computer: Computer) -> None:
    computer.monkeypatch.setattr(checks, "installed_channel", lambda: None)
    found = await computer.check()
    assert found["Browser"].state == "note"
    assert "Google Chrome" in found["Browser"].text


async def test_all_sources_are_off(computer: Computer) -> None:
    config = load_worker_config(computer.folders.config)
    off: dict[str, Any] = {
        "boards": dict.fromkeys(config.boards, False),
        "sources": {"employers": False, "web_research": False},
    }
    assert (await computer.check(**off))["Sources"].state == "problem"
    one = {**off, "boards": {**off["boards"], "bayt": True}}
    assert (await computer.check(**one))["Sources"].state == "ok"


async def test_little_free_space(computer: Computer) -> None:
    computer.free(1)
    assert (await computer.check())["Free space"].state == "note"
    computer.free(0.1)
    assert (await computer.check())["Free space"].state == "problem"


# --- jobhelper-worker doctor ---


def doctor(computer: Computer, *arguments: str) -> int:
    return main(["doctor", "--data", str(computer.folders.root), *arguments])


def test_doctor_prints_one_line_for_each_check(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    good = ("--engine", "codex", "--exchange", str(computer.shared))
    assert doctor(computer, *good) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"OK   Version: Job Helper Worker {__version__} on ")
    assert lines[1] == "OK   Program files: Complete."
    assert len(lines) == 11
    computer.broken("not_signed_in")
    assert doctor(computer, *good) == 1
    [fix] = [x for x in capsys.readouterr().out.splitlines() if not x.startswith("OK")]
    assert fix.startswith("FIX  Codex sign-in: Open a terminal")
    assert doctor(computer) == 0, "sample data needs neither Codex nor a folder"


def test_doctor_names_a_mistake_in_the_settings(
    computer: Computer, capsys: pytest.CaptureFixture[str]
) -> None:
    computer.folders.root.mkdir()
    computer.folders.config.write_text("[limits]\nai_calls = 0\n")
    assert doctor(computer) == 2
    assert "limits.ai_calls" in capsys.readouterr().err


def test_doctor_works_while_the_worker_is_open(computer: Computer) -> None:
    open_worker = Instance(computer.folders.root)
    assert open_worker.acquire()
    assert doctor(computer) == 0
    open_worker.release()


def test_gemini_starts_only_with_a_limit_and_a_key(tmp_path: Path, store: MemoryKeyring) -> None:
    def make(**changes: Any) -> Any:
        chosen = {"engine": {"name": "gemini", "model": "a-codex-model"}, **changes}
        config = load_worker_config(tmp_path / "none.toml", chosen)
        return build.make_engine(config, WorkerFolders(tmp_path))

    keys.save_gemini_key(KEY)
    with pytest.raises(ConfigError, match="0 QAR"):
        make()
    engine = make(gemini={"stop_qar": 5})
    assert isinstance(engine, GeminiEngine)
    assert engine._model == "gemini-4-hydrogen", "the name of a Codex model is not used"
    keys.delete_gemini_key()
    with pytest.raises(ConfigError, match="key"):
        make(gemini={"stop_qar": 5})


async def test_claude_gets_its_settings_and_an_empty_folder(
    tmp_path: Path, pretend_claude: PretendClaude
) -> None:
    config = WorkerConfig.model_validate(
        {"engine": {"name": "claude", "model": "opus", "effort": "low"}}
    )
    folders = WorkerFolders(tmp_path)
    engine = build.make_engine(config, folders)
    await engine.run(AITask(name="x", prompt="x", output_schema={"properties": {}}), CancelToken())
    [call] = pretend_claude.calls
    assert {"opus", "low"} <= set(call["arguments"])
    assert Path(call["folder"]).samefile(folders.claude_empty)


def test_codex_gets_its_settings_and_an_empty_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[Any] = []
    module = SimpleNamespace(CodexEngine=lambda *a, **k: made.append((a, k)) or "engine")
    monkeypatch.setitem(sys.modules, "jobhelper.shared.engines.codex", module)
    config = WorkerConfig.model_validate(
        {"engine": {"name": "codex", "model": "m", "effort": "low"}}
    )
    folders = WorkerFolders(tmp_path)
    assert build.make_engine(config, folders) == "engine"
    assert made == [((folders.codex_empty,), {"model": "m", "effort": "low"})]
    assert folders.codex_empty.is_dir()

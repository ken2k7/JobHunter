"""Start with Windows, the stored key and one worker for each computer."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest

from jobhelper.shared.config import ConfigError, load_worker_config
from jobhelper.worker import keys, power
from jobhelper.worker.instance import Instance
from jobhelper.worker.settings import join_app, save_settings
from jobhelper.worker.startup import StartWithWindows, start_command
from tests.integration.worker_tools import KEY, FakeRegistry, MemoryKeyring, memory_keyring


@pytest.fixture
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as fake:
        yield fake


# --- Start with Windows ---


def test_start_with_windows_is_off_until_it_is_turned_on() -> None:
    registry = FakeRegistry()
    windows = StartWithWindows(registry)
    assert windows.available
    assert not windows.is_on()
    windows.turn(True)
    assert windows.is_on()
    assert registry.values == {"JobHelperWorker": start_command()}
    windows.turn(False)
    windows.turn(False)
    assert not windows.is_on()
    assert registry.values == {}
    [(root, path)] = registry.opened
    assert root == "HKCU"
    assert path == r"Software\Microsoft\Windows\CurrentVersion\Run"


def test_an_old_place_of_the_program_counts_as_off() -> None:
    registry = FakeRegistry()
    registry.values["JobHelperWorker"] = r'"C:\Old place\worker.exe" --hidden'
    assert not StartWithWindows(registry).is_on()


def test_the_installed_program_starts_without_its_window(monkeypatch: pytest.MonkeyPatch) -> None:
    program = str(Path("Program Files") / "Job Helper Worker" / "worker.exe")
    monkeypatch.setattr(sys, "executable", program)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert start_command() == f'"{program}" --hidden'


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has the real registry")
def test_other_systems_do_not_offer_it() -> None:
    windows = StartWithWindows()
    assert not windows.available
    assert not windows.is_on()
    windows.turn(True)


# --- The Gemini key ---


def test_the_key_goes_only_to_the_password_store(store: MemoryKeyring) -> None:
    assert not keys.has_gemini_key()
    keys.save_gemini_key(f" {KEY}\n")
    assert store.saved == {("JobHelperWorker", "gemini"): KEY}
    assert keys.read_gemini_key() == KEY
    keys.delete_gemini_key()
    keys.delete_gemini_key()
    assert store.saved == {}


@pytest.mark.parametrize("wrong", ["", "short", f"{KEY} {KEY}", "x" * 300, "\u00e4" * 39])
def test_a_wrong_key_is_not_saved_or_repeated(store: MemoryKeyring, wrong: str) -> None:
    with pytest.raises(ConfigError) as error:
        keys.save_gemini_key(wrong)
    assert not wrong or wrong not in str(error.value)
    assert store.saved == {}


def test_a_locked_password_store_is_explained(store: MemoryKeyring) -> None:
    store.locked = True
    with pytest.raises(ConfigError, match="could not be saved"):
        keys.save_gemini_key(KEY)
    with pytest.raises(ConfigError, match="did not open"):
        keys.has_gemini_key()


# --- One worker ---


def test_only_one_worker_runs(tmp_path: Path) -> None:
    first, second = Instance(tmp_path), Instance(tmp_path)
    assert first.acquire()
    assert not second.acquire()
    second.release()
    assert not second.acquire(), "the second copy cannot take the lock away"
    first.release()
    assert second.acquire()
    second.release()


def test_a_second_start_shows_the_first_window(tmp_path: Path) -> None:
    first = Instance(tmp_path)
    assert first.acquire()
    assert not first.is_asked_to_show()
    answers: list[bool] = []
    second = threading.Thread(target=lambda: answers.append(Instance(tmp_path).show_first()))
    second.start()
    while not first.is_asked_to_show():
        assert second.is_alive()
    second.join(5)
    assert answers == [True]
    assert not first.is_asked_to_show(), "once for each start"
    assert not Instance(tmp_path).show_first(0.2), "a worker in a terminal has no window"
    assert not first.is_asked_to_show()
    first.release()


def test_the_open_worker_can_be_stopped(tmp_path: Path) -> None:
    first = Instance(tmp_path)
    assert first.acquire()
    assert not Instance(tmp_path).stop_first(0.3), "a worker in a terminal does not look"
    assert not first.is_asked_to_quit()
    answers: list[bool] = []
    second = threading.Thread(target=lambda: answers.append(Instance(tmp_path).stop_first(10)))
    second.start()
    while not first.is_asked_to_quit():
        assert second.is_alive()
    first.release()
    second.join(10)
    assert answers == [True]
    assert Instance(tmp_path).stop_first(0), "nothing is open"
    assert first.acquire()
    assert not first.is_asked_to_quit(), "an old wish does not stop the next worker"
    first.release()


# --- One laptop for everything ---


def test_the_app_brings_its_folder_and_the_helper_keeps_the_ai(tmp_path: Path) -> None:
    file = tmp_path / "config.toml"
    join_app(file, tmp_path / "exchange")
    config = load_worker_config(file)
    assert (config.engine.name, config.exchange_folder) == ("claude", str(tmp_path / "exchange"))
    save_settings(file, {"engine": {"name": "gemini"}, "limits": {"batches_per_day": 3}})
    before = file.read_bytes()
    join_app(file, tmp_path / "exchange")
    assert file.read_bytes() == before
    join_app(file, tmp_path / "other")
    config = load_worker_config(file)
    assert (config.engine.name, config.limits.batches_per_day) == ("gemini", 3)
    assert config.exchange_folder == str(tmp_path / "other")
    save_settings(file, {"engine": {"name": "mock"}})
    join_app(file, tmp_path / "other")
    assert load_worker_config(file).engine.name == "mock", "sample data is a choice, too"


def test_a_crash_does_not_block_the_next_start(tmp_path: Path) -> None:
    script = (
        "import os, sys; from pathlib import Path; from jobhelper.worker.instance import Instance;"
        "i = Instance(Path(sys.argv[1])); assert i.acquire(); os._exit(9)"
    )
    done = subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=False)
    assert done.returncode == 9
    instance = Instance(tmp_path)
    assert instance.acquire()
    instance.release()


# --- Staying awake ---


@pytest.mark.parametrize("ends_badly", [False, True])
def test_a_mac_stays_awake_only_during_the_work(
    monkeypatch: pytest.MonkeyPatch, ends_badly: bool
) -> None:
    did: list[str] = []

    class Helper:
        def __init__(self, command: list[str]) -> None:
            did.append(" ".join(command))

        def terminate(self) -> None:
            did.append("terminate")

        def wait(self) -> None:
            did.append("wait")

    monkeypatch.setattr(power.sys, "platform", "darwin")
    monkeypatch.setattr(power.subprocess, "Popen", Helper)
    with suppress(RuntimeError), power.stay_awake():
        assert did == [f"/usr/bin/caffeinate -i -w {os.getpid()}"]
        if ends_badly:
            raise RuntimeError("the batch failed")
    assert did[1:] == ["terminate", "wait"]


def test_work_goes_on_when_the_computer_cannot_be_kept_awake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(command: list[str]) -> None:
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(power.sys, "platform", "darwin")
    monkeypatch.setattr(power.subprocess, "Popen", missing)
    with power.stay_awake():
        pass

"""One laptop for everything: the app starts and stops the worker beside it."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from jobhelper.app import main as app_main
from jobhelper.app.companion import Companion
from jobhelper.shared.paths import AppFolders
from tests.integration.app_tools import running_app
from tests.integration.test_recovery import Bin, delete_everything
from tests.integration.worker_tools import MemoryKeyring, memory_keyring

# Stands in for the worker. It writes down how it was started and leaves a working copy.
PRETEND = """
import json, os, sys
from pathlib import Path
here = Path(sys.argv[1])
with (here / "calls.txt").open("a") as calls:
    calls.write(json.dumps(sys.argv[2:]) + "\\n")
work = here / "worker" / "work"
work.mkdir(parents=True, exist_ok=True)
(work / "copy.json").write_text("{}")
"""


@pytest.fixture
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as keyring:
        yield keyring


def calls(root: Path) -> list[list[str]]:
    file = root / "calls.txt"
    return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


def test_the_app_starts_the_worker_and_deletes_its_files_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: MemoryKeyring
) -> None:
    root = tmp_path
    script = root / "pretend.py"
    script.write_text(PRETEND)
    command = [sys.executable, str(script), str(root)]
    monkeypatch.setattr(app_main, "worker_command", lambda *, wanted: command if wanted else None)
    Bin(monkeypatch, root / "bin")
    text = delete_everything(root, monkeypatch, "--one-laptop")
    assert text == "All Job Helper data was deleted from this laptop."
    data = ["--data", str(root / "worker")]
    folder = str(AppFolders(root / "app", root / "files").data_root / "exchange")
    started = [*data, "--hidden", "--beside-app", folder]
    assert sorted(calls(root)) == sorted([started, [*data, "--quit"]])
    assert not (root / "app").exists()
    assert not (root / "worker").exists()


def test_a_worker_that_is_missing_does_not_stop_the_app(tmp_path: Path) -> None:
    companion = Companion([str(tmp_path / "gone.exe")], tmp_path / "exchange", tmp_path / "worker")
    companion.start()
    assert companion.exchange.is_dir()
    assert not companion.stop()


def test_there_is_no_folder_to_choose(tmp_path: Path) -> None:
    own = tmp_path / "app" / "exchange"
    own.mkdir(parents=True)
    with running_app(tmp_path, own_exchange=own) as app:
        session = app.client.get("/api/session").json()
        assert (session["helper_here"], session["helper_state"]) == (True, "off")
        assert app.client.post("/api/settings/exchange-folder").status_code == 409
    with running_app(tmp_path) as app:
        session = app.client.get("/api/session").json()
        assert (session["helper_here"], session["helper_state"]) == (False, "not_connected")

"""The installed programs get the same parts as the source code (SPEC.md Section 4.2)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from jobhelper import __version__
from jobhelper.app.companion import worker_command
from jobhelper.app.services import updates
from jobhelper.shared.checks import check_parts
from jobhelper.shared.running import has_terminal
from jobhelper.worker.checks import can_read_pages

ROOT = Path(__file__).parents[2]
PACKAGING = ROOT / "packaging"


def test_missing_parts_are_named(tmp_path: Path) -> None:
    there = tmp_path / "there.txt"
    there.touch()
    assert check_parts("Job Helper", ["json"], [there]).state == "ok"
    check = check_parts("Job Helper", ["json", "no_such_part"], [there, tmp_path / "gone.txt"])
    assert check.state == "problem"
    assert "gone.txt, no_such_part. Install Job Helper again." in check.text


def test_the_worker_checks_that_it_can_read_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    assert can_read_pages()


def loaded(code: str) -> set[str]:
    show = f"{code}; import sys; print(*sys.modules)"
    done = subprocess.run([sys.executable, "-c", show], capture_output=True, text=True, check=True)
    return set(done.stdout.split())


def test_dads_program_has_no_code_for_searching() -> None:
    """Its installer leaves these out, so nothing may need them at the start."""
    modules = loaded("import jobhelper.app.main, jobhelper.app.checks, jobhelper.app.tour")
    left_out = (
        "jobhelper.worker",
        "jobhelper.shared.engines.codex",
        "jobspy",
        "pandas",
        "playwright",
    )
    assert not [name for name in modules if name.startswith(left_out)]


def test_the_worker_has_no_code_of_dads_program() -> None:
    modules = loaded("import jobhelper.worker.main, jobhelper.worker.service")
    assert not [name for name in modules if name.startswith("jobhelper.app")]


@pytest.mark.parametrize("name", ["app", "worker"])
def test_the_names_in_the_installer_fit_the_program(name: str) -> None:
    script = (PACKAGING / "installer" / f"{name}.iss").read_text("utf-8")
    defined = dict(re.findall(r'^#define (\w+) "([^"]+)"', script, re.MULTILINE))
    recipe = (PACKAGING / f"{name}.spec").read_text("utf-8")
    assert f'TITLE, PROGRAM = "{defined["Title"]}", "{defined["Program"]}"' in recipe
    main = (ROOT / "src" / "jobhelper" / name / "main.py").read_text("utf-8")
    assert f'mark_running("{defined["Mark"]}")' in main


def test_the_app_finds_the_worker_where_the_installer_puts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert worker_command() is None, "from the source code only when it is wanted"
    assert worker_command(wanted=True) == [sys.executable, "-m", "jobhelper.worker.main"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "JobHelper.exe"))
    assert worker_command(wanted=True) is None, "the plain installer has no worker"
    program = tmp_path / "worker" / "JobHelperWorker.exe"
    program.parent.mkdir()
    program.touch()
    assert worker_command() == [str(program)]
    script = (PACKAGING / "installer" / "app.iss").read_text("utf-8")
    assert "{app}\\worker\\JobHelperWorker.exe" in script


def test_the_installer_asks_for_no_administrator() -> None:
    script = (PACKAGING / "installer" / "common.iss").read_text("utf-8")
    assert "PrivilegesRequired=lowest" in script
    assert "{localappdata}\\Programs\\{#Title}" in script
    assert "MinVersion=10.0.17763" in script  # Dad's laptop has Windows 10.
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_the_installer_understands_the_button_for_a_new_version() -> None:
    """The app starts it with these options, and finds it on GitHub by these names."""
    script = (PACKAGING / "installer" / "common.iss").read_text("utf-8")
    [name] = re.findall(r"\{param:(\w+)\|0\}", script)
    assert f"/{name}=1" in updates.OPTIONS
    assert "Flags: nowait; Check: OpensAgain" in script
    assert "CheckForMutexes('{#Mark}')" in script
    build = (PACKAGING / "build.ps1").read_text("utf-8")
    assert f"$release\\{updates.INSTALLER}" in build
    assert f"$release\\{updates.SUMS}" in build
    test = (PACKAGING / "test-installers.ps1").read_text("utf-8")
    assert ", ".join(f"'{option}'" for option in updates.OPTIONS) in test


def test_an_installed_program_shows_its_messages_in_a_box(monkeypatch: pytest.MonkeyPatch) -> None:
    assert has_terminal()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert not has_terminal()

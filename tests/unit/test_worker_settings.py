"""The Helper's own settings file (SPEC.md Section 10.1)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.shared.config import ConfigError, load_worker_config
from jobhelper.worker.settings import change_from_window, save_settings, to_toml

TEXT = st.text(st.characters(codec="utf-8"), max_size=30)
VALUES = st.one_of(
    st.booleans(),
    st.integers(-(2**63), 2**63 - 1),
    st.floats(allow_nan=False, allow_infinity=False),
    TEXT,
    st.lists(TEXT, max_size=3),
)
TABLES = st.recursive(
    st.dictionaries(TEXT, VALUES, max_size=4),
    lambda inner: st.dictionaries(TEXT, st.one_of(VALUES, inner), max_size=4),
    max_leaves=12,
)


@given(TABLES)
def test_everything_that_is_written_reads_back_the_same(data: dict[str, Any]) -> None:
    assert tomllib.loads(to_toml(data)) == data


@pytest.mark.parametrize(
    "folder",
    [
        "C:\\Users\\Sam\\OneDrive\\JobHelperExchange",
        "C:\\new\\table\\u0041",  # Looks like escapes for a new line, a tab and a letter.
        '/Users/sam/My "shared" folder',
        "D:\\Ordner f\u00fcr \u0623\u0628\u064a \U0001f4c1\\",
        "/Users/sam/line\nbreak\x7f",
    ],
)
def test_folder_names_are_kept_exactly(tmp_path: Path, folder: str) -> None:
    file = tmp_path / "config.toml"
    save_settings(file, {"exchange_folder": folder})
    assert tomllib.loads(file.read_text(encoding="utf-8")) == {"exchange_folder": folder}
    assert load_worker_config(file).exchange_folder == folder.strip()


def test_a_value_that_toml_does_not_know_is_refused() -> None:
    with pytest.raises(ConfigError):
        to_toml({"x": None})


def test_new_limits_reach_a_file_that_never_chose_its_own(tmp_path: Path) -> None:
    """What version 0.10.0 wrote. Its limits were 60 calls and 90 minutes."""
    file = tmp_path / "config.toml"
    file.write_text('exchange_folder = "x"\n[engine]\nname = "claude"\n', encoding="utf-8")
    config = load_worker_config(file)
    assert (config.limits.ai_calls, config.limits.batch_minutes) == (180, 180)
    file.write_text("[limits]\nai_calls = 40\n", encoding="utf-8")
    config = load_worker_config(file)
    assert (config.limits.ai_calls, config.limits.batch_minutes) == (40, 180), "his own choice"


def test_only_changed_values_are_written(tmp_path: Path) -> None:
    file = tmp_path / "worker" / "config.toml"
    save_settings(file, {"boards": {"bayt": False, "indeed": True}, "limits": {"ai_calls": 180}})
    assert tomllib.loads(file.read_text()) == {"boards": {"bayt": False}}
    save_settings(file, {"engine": {"name": "codex"}, "limits": {"batch_minutes": 45}})
    config = load_worker_config(file)
    assert (config.engine.name, config.limits.batch_minutes) == ("codex", 45)
    assert (config.boards["bayt"], config.boards["indeed"]) == (False, True)
    # Back to the usual value: nothing about it stays in the file.
    save_settings(file, {"boards": {"bayt": True}})
    assert "boards" not in tomllib.loads(file.read_text())
    assert [path.name for path in file.parent.iterdir()] == ["config.toml"]


def test_a_wrong_value_changes_nothing(tmp_path: Path) -> None:
    file = tmp_path / "config.toml"
    save_settings(file, {"automatic": False})
    before = file.read_bytes()
    with pytest.raises(ConfigError, match=r"limits\.ai_calls"):
        save_settings(file, {"limits": {"ai_calls": 0}})
    assert file.read_bytes() == before


def test_a_file_with_a_typing_mistake_is_not_replaced(tmp_path: Path) -> None:
    file = tmp_path / "config.toml"
    file.write_text('exchange_folder = "C:\\Users"\n')
    with pytest.raises(ConfigError, match="cannot be read"):
        save_settings(file, {"automatic": False})
    assert file.read_text() == 'exchange_folder = "C:\\Users"\n'


def test_the_page_can_change_its_own_controls() -> None:
    assert change_from_window("automatic", False) == {"automatic": False}
    assert change_from_window("boards.bayt", False) == {"boards": {"bayt": False}}
    assert change_from_window("engine.name", "codex") == {"engine": {"name": "codex"}}
    assert change_from_window("limits.ai_calls", 30) == {"limits": {"ai_calls": 30}}
    change = change_from_window("gemini.stop_qar", 5)
    assert change == {"gemini": {"stop_qar": 5}}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("exchange_folder", "/somewhere"),
        ("engine.model", "x"),
        ("engine.scenario", "slow"),
        ("engine.name", True),
        ("automatic", "yes"),
        ("boards", {"bayt": False}),
        ("boards.bayt", "false"),
        ("boards.new", True),
        ("limits.ai_calls", True),
        ("limits.ai_calls", "30"),
        ("limits.other", 3),
        ("", 1),
        ("made.up", True),
    ],
)
def test_the_page_can_change_nothing_else(name: str, value: Any) -> None:
    with pytest.raises(ConfigError, match="cannot be changed here"):
        change_from_window(name, value)


def test_gemini_costs_nothing_until_the_helper_changes_it(tmp_path: Path) -> None:
    assert load_worker_config(tmp_path / "none.toml").gemini.stop_qar == 0

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.shared.paths import (
    PATH_LIMIT,
    AppFolders,
    PathTooLongError,
    batch_folder_name,
    documents_folder,
    fit_name,
    is_inside,
    job_folder_name,
    next_version_path,
    path_length,
    resume_file_stem,
    safe_name,
    sha256_file,
    unique_path,
    was_edited,
    write_atomic,
)

any_text = st.text(st.characters(codec=None), max_size=300)


@given(any_text, st.integers(min_value=8, max_value=80))
def test_every_name_is_accepted_by_windows(text: str, limit: int) -> None:
    name = safe_name(text, limit)
    assert name
    assert path_length(name) <= limit
    assert not re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
    assert name == name.strip(" .")
    assert name.split(".")[0].strip().upper() not in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT9"}
    name.encode("utf-8")


@given(any_text, st.integers(min_value=8, max_value=80))
def test_cleaning_a_clean_name_changes_nothing(text: str, limit: int) -> None:
    once = safe_name(text, limit)
    assert safe_name(once, limit) == once


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Example Logistics", "Example Logistics"),
        ("A/B: Testing <Ltd>", "A B Testing Ltd"),
        ("Trailing dots...  ", "Trailing dots"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("COM1", "_COM1"),
        ("Company", "Company"),
        ("..", "Unnamed"),
        ("", "Unnamed"),
        ("شركة المثال", "شركة المثال"),
        ("line\nbreak\ttab", "line break tab"),
        ("right\u202eto-left", "right to-left"),
    ],
)
def test_known_names(text: str, expected: str) -> None:
    assert safe_name(text, 40) == expected


def test_folder_and_file_names_follow_the_spec() -> None:
    assert batch_folder_name(date(2026, 12, 24), 1) == "2026-12-24 Batch 01"
    assert (
        job_folder_name(1, "Example Logistics", "Operations Supervisor")
        == "01 - Example Logistics - Operations Supervisor"
    )
    assert (
        resume_file_stem("Sam Rivera", "Example Logistics")
        == "Resume - Sam Rivera - Example Logistics"
    )
    long = job_folder_name(2, "C" * 200, "R" * 200)
    assert long == f"02 - {'C' * 40} - {'R' * 60}"


def test_repeated_names_get_a_number_and_nothing_is_overwritten(tmp_path: Path) -> None:
    names = []
    for text in ("first", "second", "third"):
        path = unique_path(tmp_path, "Notes", ".docx")
        path.write_text(text)
        names.append(path.name)
    assert names == ["Notes.docx", "Notes (2).docx", "Notes (3).docx"]
    assert (tmp_path / "Notes.docx").read_text() == "first"


@given(st.integers(min_value=20, max_value=215), st.integers(min_value=1, max_value=300))
def test_full_paths_stay_under_the_limit(folder_length: int, stem_length: int) -> None:
    folder = Path("/" + "f" * (folder_length - 1))
    name = fit_name(folder, "s" * stem_length, ".docx", reserve=6)
    assert path_length(folder / name) + 6 <= PATH_LIMIT
    assert name.endswith(".docx")


def test_a_hopeless_folder_is_reported() -> None:
    with pytest.raises(PathTooLongError):
        fit_name(Path("/" + "f" * 235), "Resume", ".docx")


def test_edited_files_get_a_new_version(tmp_path: Path) -> None:
    original = tmp_path / "Resume - Sam Rivera - Example Logistics.docx"
    original.write_bytes(b"generated")
    saved = sha256_file(original)
    assert not was_edited(original, saved)
    original.write_bytes(b"edited by Dad")
    assert was_edited(original, saved)

    second, number = next_version_path(original)
    assert (second.name, number) == ("Resume - Sam Rivera - Example Logistics v2.docx", 2)
    second.write_bytes(b"again")
    third, number = next_version_path(second)
    assert (third.name, number) == ("Resume - Sam Rivera - Example Logistics v3.docx", 3)
    assert original.read_bytes() == b"edited by Dad"


def test_links_and_dots_cannot_leave_a_folder(tmp_path: Path) -> None:
    inside = tmp_path / "Jobs"
    inside.mkdir()
    assert is_inside(inside / "a" / "b.docx", inside)
    assert not is_inside(inside / ".." / "other", inside)
    if sys.platform != "win32":
        (inside / "link").symlink_to(tmp_path)
        assert not is_inside(inside / "link" / "secret.txt", inside)


def test_atomic_writes_replace_the_file_and_leave_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "file.json"
    write_atomic(target, b"one")
    write_atomic(target, b"two")
    assert target.read_bytes() == b"two"

    def fail(_: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("jobhelper.shared.paths.os.fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        write_atomic(target, b"three")
    assert target.read_bytes() == b"two"
    assert [p.name for p in tmp_path.iterdir()] == ["file.json"]


def test_app_folders_match_the_spec(tmp_path: Path) -> None:
    folders = AppFolders(tmp_path / "JobHelper", tmp_path / "Documents" / "Job Helper")
    assert folders.database == tmp_path / "JobHelper" / "data" / "jobhelper.db"
    assert folders.tracker.name == "Job Tracker.xlsx"
    assert folders.jobs.parent == folders.files_root
    assert not is_inside(folders.database, folders.files_root)


def test_documents_folder_is_found_on_this_computer() -> None:
    assert documents_folder().is_absolute()

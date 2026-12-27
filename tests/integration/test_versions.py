"""Versions of resumes and letters: nothing is lost, and every change can be taken back."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from docx import Document

from jobhelper.app.services import files as files_module
from jobhelper.app.services.versions import ResumeState
from jobhelper.app.tour import fill_tour
from jobhelper.shared.logging import set_private_details
from jobhelper.shared.models import CitedText, CoverLetter
from tests import own_resumes
from tests.integration.app_tools import AppUnderTest, running_app

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
NAMES = "- Sam Rivera - Example Logistics"


@pytest.fixture
def app() -> Iterator[AppUnderTest]:
    with (
        TemporaryDirectory(prefix="jh") as folder,
        running_app(Path(folder), clock=lambda: NOW) as made,
    ):
        fill_tour(made.state)
        with made.state.db.writing() as connection:  # Two jobs are enough here.
            connection.execute("DELETE FROM jobs WHERE id > 2")
        yield made
    set_private_details(None)


def make(app: AppUnderTest) -> None:
    app.state.files.make_waiting()


def details(app: AppUnderTest, job_id: int = 1) -> dict[str, Any]:
    job: dict[str, Any] = app.client.get(f"/api/jobs/{job_id}").json()
    return job


def words(path: str | Path) -> str:
    return "\n".join(p.text for p in Document(str(path)).paragraphs)


def rows(app: AppUnderTest, query: str) -> list[tuple[Any, ...]]:
    with app.state.db.reading() as connection:
        return [tuple(row) for row in connection.execute(query).fetchall()]


def as_older_version_left_it(app: AppUnderTest) -> str:
    """A job that 0.10.0 has made: some points are gone, and nothing is known about versions."""
    make(app)
    path: str = details(app)["resume_path"]
    [(text,)] = rows(app, "SELECT resume_json FROM jobs WHERE id = 1")
    resume = json.loads(text)
    lost = resume["experience"][0]["bullets"].pop()
    resume["experience"][1]["bullets"].pop(0)
    document = Document(path)
    for paragraph in list(document.paragraphs):
        if paragraph.text.rstrip(".") == lost["text"].rstrip("."):
            paragraph._p.getparent().remove(paragraph._p)
    document.save(path)
    with app.state.db.writing() as connection:
        connection.execute("DELETE FROM document_versions")
        connection.execute("UPDATE files SET document_version = NULL")
        connection.execute("DELETE FROM files WHERE kind = 'cover_letter'")
        connection.execute(
            "UPDATE jobs SET resume_json = ?, letter_json = NULL WHERE id = 1",
            (json.dumps(resume),),
        )
    return str(lost["text"]).rstrip(".")


# --- The files of a search ---


def test_the_letter_is_ready_to_send(app: AppUnderTest) -> None:
    make(app)
    job = details(app)
    assert Path(job["cover_letter_path"]).name == f"Cover letter {NAMES}.docx"
    lines = [line for line in words(job["cover_letter_path"]).split("\n") if line]
    assert lines[0] == lines[-1] == "Sam Rivera"
    assert "+974 5555 0100" in lines[1] + lines[2]
    assert "26 December 2026" in lines
    assert "Application for Operations Supervisor" in lines
    assert lines[-2] == "Yours sincerely,"
    # The words between are the same as on the screen.
    shown = job["cover_letter"].split("\n\n")
    assert shown[0] == "Dear Hiring Manager,"
    assert lines[lines.index(shown[0]) : -2] == shown
    assert "[" not in "".join(lines)


def test_an_untrue_letter_is_never_made(app: AppUnderTest) -> None:
    [(text,)] = rows(app, "SELECT letter_json FROM jobs WHERE id = 1")
    letter = json.loads(text)
    letter["paragraphs"][1] = [{"text": "I managed 90 people.", "source_ids": ["E1B1"]}]
    with app.state.db.writing() as connection:
        connection.execute("UPDATE jobs SET letter_json = ? WHERE id = 1", (json.dumps(letter),))
    make(app)
    job = details(app)
    assert (job["files_state"], job["cover_letter"], job["cover_letter_path"]) == (
        "ready",
        None,
        None,
    )
    warnings = app.client.get("/api/batches/1").json()["warnings"]
    assert any(w.startswith("There is no cover letter for Example Logistics") for w in warnings)


def test_no_line_of_the_resume_is_left_out(app: AppUnderTest) -> None:
    make(app)
    job = details(app)
    assert job["has_left_out_lines"] is False
    assert {change["kind"] for change in job["resume_changes"]} <= {
        "moved",
        "reordered",
        "reworded",
    }


# --- Jobs from an older version ---


def test_older_resumes_stay_and_show_what_was_left_out(app: AppUnderTest) -> None:
    lost = as_older_version_left_it(app)
    path = Path(details(app)["resume_path"])
    before = path.read_bytes()
    assert details(app)["resume_changes"] == []  # Not known yet.
    make(app)
    job = details(app)
    assert path.read_bytes() == before
    left_out = [change for change in job["resume_changes"] if change["kind"] == "left_out"]
    assert [change["before"][0].rstrip(".") for change in left_out] == [lost]
    assert left_out[0]["why"].startswith("Older versions of Job Helper")
    assert job["has_left_out_lines"] is True
    assert job["cover_letter"] is None
    assert rows(app, "SELECT version, made_by FROM document_versions WHERE job_id = 1") == [
        (1, "older")
    ]


def test_an_older_resume_without_its_file_still_has_a_list(app: AppUnderTest) -> None:
    as_older_version_left_it(app)
    Path(details(app)["resume_path"]).unlink()
    make(app)
    kinds = [change["kind"] for change in details(app)["resume_changes"]]
    assert kinds.count("left_out") == 2


def test_everything_can_be_put_back(app: AppUnderTest) -> None:
    lost = as_older_version_left_it(app)
    make(app)
    old = Path(details(app)["resume_path"])
    before = old.read_bytes()
    answer = app.client.post("/api/jobs/1/put-back")
    assert answer.status_code == 200, answer.text
    job = answer.json()["job"]
    assert old.read_bytes() == before
    assert Path(job["resume_path"]).name == f"Resume {NAMES} v2.docx"
    assert lost in words(job["resume_path"])
    assert lost not in words(old)
    assert job["has_left_out_lines"] is False
    # The notes tell the same story.
    notes = words(old.with_name("Notes.docx"))
    assert "Left out a line" not in notes


# --- New versions ---


def with_new_first_point(app: AppUnderTest, text: str) -> ResumeState:
    job = app.state.files.ready_job(1)
    state = app.state.files.complete_state(job)
    first = state.resume.experience[0]
    bullets = [CitedText(text=text, source_ids=["E1B1"]), *first.bullets[1:]]
    if first.bullets[0].source_ids != ["E1B1"]:
        bullets = [
            CitedText(text=text, source_ids=["E1B1"]) if b.source_ids[0] == "E1B1" else b
            for b in first.bullets
        ]
    changed = first.model_copy(update={"bullets": bullets})
    resume = state.resume.model_copy(update={"experience": [changed, *state.resume.experience[1:]]})
    return replace(state, resume=resume)


NEW = "Across two shifts, supervised a team of 18"


@pytest.mark.parametrize("own", [False, True])
def test_a_change_is_a_new_file_and_can_be_undone(app: AppUnderTest, own: bool) -> None:
    if own:
        app.client.post(
            "/api/profile/upload",
            content=own_resumes.two_columns(),
            headers={"X-File-Name": "CV.docx"},
        )
    make(app)
    first = Path(details(app)["resume_path"])
    before = first.read_bytes()

    def all_words(path: Path) -> str:
        document = Document(str(path))
        cells = [c for table in document.tables for row in table.rows for c in row.cells]
        return "\n".join(p.text for part in [document, *cells] for p in part.paragraphs)

    done = app.state.files.change_resume(1, with_new_first_point(app, NEW), "chat")
    assert (done.number, done.file_name, done.was_edited, done.put_back) == (
        2,
        f"Resume {NAMES} v2.docx",
        False,
        False,
    )
    assert [(change.kind, change.after) for change in done.changes] == [
        ("reworded", [f"{NEW}." if not own else NEW])
    ] or NEW in done.changes[0].after[0]
    assert first.read_bytes() == before
    second = Path(details(app)["resume_path"])
    assert NEW in all_words(second)
    back = app.state.files.undo(1, "resume", 2)
    third = Path(details(app)["resume_path"])
    assert third.name == back.file_name == f"Resume {NAMES} v3.docx"
    assert all_words(third) == all_words(first)
    # Only the newest version can be undone.
    with pytest.raises(files_module.ApiError, match="changed"):
        app.state.files.undo(1, "resume", 2)


def test_words_without_a_place_in_dads_own_file_change_nothing(app: AppUnderTest) -> None:
    """This file has no headline. A new one must not cost him the look of his file."""
    own = {"content": own_resumes.sentences(), "headers": {"X-File-Name": "CV.docx"}}
    assert app.client.post("/api/profile/upload", **own).json()["layout"]["is_own"]  # type: ignore[arg-type]
    make(app)
    before = details(app)
    state = app.state.files.complete_state(app.state.files.ready_job(1))
    headline = state.resume.headline.model_copy(update={"text": "Leader of warehouse teams"})
    wanted = replace(state, resume=state.resume.model_copy(update={"headline": headline}))
    with pytest.raises(files_module.DoesNotFit) as problem:
        app.state.files.change_resume(1, wanted, "chat")
    assert problem.value.words == ["Leader of warehouse teams"]
    assert details(app) == before
    # Other changes are made, and only the headline is named.
    both = with_new_first_point(app, NEW)
    both = replace(both, resume=both.resume.model_copy(update={"headline": headline}))
    done = app.state.files.change_resume(1, both, "chat")
    assert done.unused == ["Leader of warehouse teams"]
    assert [change.kind for change in done.changes] == ["reworded"]


def test_a_file_that_dad_edited_is_named(app: AppUnderTest) -> None:
    make(app)
    first = Path(details(app)["resume_path"])
    document = Document(str(first))
    document.add_paragraph("My own line")
    document.save(str(first))
    done = app.state.files.change_resume(1, with_new_first_point(app, NEW), "chat")
    assert done.was_edited
    assert "My own line" in words(first)


def test_changing_an_older_resume_puts_the_lines_back_first(app: AppUnderTest) -> None:
    lost = as_older_version_left_it(app)
    make(app)
    done = app.state.files.change_resume(1, with_new_first_point(app, NEW), "chat")
    assert done.put_back
    assert [change.kind for change in done.changes] == ["reworded"]
    assert lost in words(details(app)["resume_path"])
    app.state.files.undo(1, "resume", done.number)
    now = words(details(app)["resume_path"])
    assert lost in now
    assert NEW not in now


def test_letters_have_versions_too(app: AppUnderTest) -> None:
    make(app)
    old = Path(details(app)["cover_letter_path"])
    [(text,)] = rows(app, "SELECT letter_json FROM jobs WHERE id = 1")
    letter = json.loads(text)
    letter["paragraphs"][-1].append({"text": "I can start in January.", "source_ids": ["HIM"]})
    done = app.state.files.change_letter(1, CoverLetter.model_validate(letter), "chat")
    assert done.file_name == f"Cover letter {NAMES} v2.docx"
    assert [(change.kind, change.after) for change in done.changes] == [
        ("added", ["I can start in January."])
    ]
    assert "I can start in January." in details(app)["cover_letter"]
    app.state.files.undo(1, "cover_letter", 2)
    assert "January" not in details(app)["cover_letter"]
    assert "January" not in words(details(app)["cover_letter_path"])
    assert old.exists()


def test_a_full_disk_saves_nothing(app: AppUnderTest, monkeypatch: pytest.MonkeyPatch) -> None:
    make(app)
    before = details(app)
    state = with_new_first_point(app, NEW)

    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files_module, "write_atomic", full)
    with pytest.raises(files_module.ApiError, match="not_saved"):
        app.state.files.change_resume(1, state, "chat")
    assert details(app) == before


def test_each_file_comes_back_as_it_was(app: AppUnderTest) -> None:
    make(app)
    first = Path(details(app)["resume_path"])
    before = words(first)
    app.state.files.change_resume(1, with_new_first_point(app, NEW), "chat")
    after = words(details(app)["resume_path"])
    first.unlink()
    [batch] = app.client.get("/api/files/tree").json()["batches"]
    [gone] = [file for file in batch["jobs"][0]["files"] if not file["exists"]]
    assert app.client.post(f"/api/files/{gone['id']}/create").status_code == 200
    assert words(first) == before
    assert words(details(app)["resume_path"]) == after


def test_the_letter_uses_the_letters_of_dads_resume(app: AppUnderTest) -> None:
    from docx.shared import Pt

    document = Document(io.BytesIO(own_resumes.typed_points()))
    document.styles["Normal"].font.name = "Georgia"
    document.styles["Normal"].font.size = Pt(10.5)
    for paragraph in document.paragraphs:
        for run in paragraph.runs:
            run.font.name = run.font.size = None
    answer = app.client.post(
        "/api/profile/upload",
        content=own_resumes.saved(document),
        headers={"X-File-Name": "CV.docx"},
    )
    assert answer.json()["layout"]["is_own"], answer.text
    make(app)
    normal = Document(details(app)["cover_letter_path"]).styles["Normal"]
    assert (normal.font.name, normal.font.size) == ("Georgia", Pt(10.5))


def test_a_letter_can_be_a_pdf(app: AppUnderTest) -> None:
    make(app)
    app.state.word.installed = True  # type: ignore[attr-defined]
    answer = app.client.post("/api/jobs/1/pdf", json={"what": "cover_letter"})
    assert answer.status_code == 200, answer.text
    assert app.shown == [Path(details(app)["cover_letter_path"]).with_suffix(".pdf")]
    assert answer.json()["job"]["events"][0]["kind"] == "created"
    answer = app.client.post("/api/jobs/1/open", json={"what": "cover_letter"})
    assert answer.status_code == 200

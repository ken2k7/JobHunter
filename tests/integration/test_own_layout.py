"""New resumes in the look of Dad's own file, from the upload to the finished folder."""

from __future__ import annotations

import copy
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import quote

import pytest
from docx import Document

from jobhelper.app.documents.own_layout import OwnLayout
from jobhelper.app.tour import fill_tour
from jobhelper.shared.logging import configure_logging, set_private_details
from tests import own_resumes
from tests.integration.app_tools import AppUnderTest, PretendWord, running_app
from tests.own_resumes import CONTACT, PROFILE

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
STANDARD = "New resumes have the look of Job Helper, not of your own file. My profile says why."
OWN = {"is_own": True, "problems": [], "not_found": []}
NOT_WORD = {"kind": "not_word", "name": ""}


@pytest.fixture
def word() -> PretendWord:
    return PretendWord()


@pytest.fixture
def app(word: PretendWord) -> Iterator[AppUnderTest]:
    """Eight imported jobs without files, and no resume file yet."""
    with (
        TemporaryDirectory(prefix="jh") as folder,
        running_app(Path(folder), clock=lambda: NOW, word=word) as made,
    ):
        fill_tour(made.state)
        yield made
    set_private_details(None)


def upload(app: AppUnderTest, data: bytes, name: str = "My CV.docx") -> Any:
    answer = app.client.post(
        "/api/profile/upload", content=data, headers={"X-File-Name": quote(name)}
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["layout"]


def layout(app: AppUnderTest) -> Any:
    return app.client.get("/api/profile").json()["layout"]


def make(app: AppUnderTest) -> list[Path]:
    """The resumes of all eight jobs, in the order of the list."""
    app.state.files.make_waiting()
    with app.state.db.reading() as connection:
        states = connection.execute("SELECT DISTINCT files_state FROM jobs").fetchall()
    assert [row["files_state"] for row in states] == ["ready"]
    return sorted(app.folders.jobs.rglob("Resume - *.docx"))


def is_own(file: Path) -> bool:
    return 'w:fill="DCE6F1"' in Document(str(file)).element.xml


def warnings(app: AppUnderTest) -> list[str]:
    found: list[str] = app.client.get("/api/batches/1").json()["warnings"]
    return found


def number_of_points(app: AppUnderTest) -> list[int]:
    """For each employer, in the resume for the first job."""
    with app.state.db.reading() as connection:
        saved = connection.execute("SELECT resume_json FROM jobs WHERE id = 1").fetchone()
    return [len(job["bullets"]) for job in json.loads(saved["resume_json"])["experience"]]


def corrected(**changes: Any) -> dict[str, Any]:
    profile = copy.deepcopy(PROFILE)
    profile["experience"][0].update(changes)
    return profile


def test_every_resume_of_a_search_keeps_the_look(app: AppUnderTest) -> None:
    before = warnings(app)
    assert layout(app) is None
    assert upload(app, own_resumes.two_columns()) == OWN
    files = make(app)
    assert len(files) == 8
    assert all(is_own(file) for file in files)
    assert all(len(Document(str(file)).inline_shapes) == 1 for file in files)
    assert warnings(app) == before


def test_the_list_of_changes_says_what_is_in_the_file(app: AppUnderTest) -> None:
    upload(app, own_resumes.two_columns())
    first = make(app)[0]
    cells = Document(str(first)).tables[0].rows[0].cells
    text = [p.text.strip().rstrip(".") for cell in cells for p in cell.paragraphs]
    with app.state.db.reading() as connection:
        saved = connection.execute("SELECT resume_json FROM jobs WHERE id = 1").fetchone()
    resume = json.loads(saved["resume_json"])
    points = [b["text"].rstrip(".") for job in resume["experience"] for b in job["bullets"]]
    assert [line for line in text if line in points] == points
    # The skills stand below each other in this file, so their order did not change.
    assert resume["skill_ids"] == [skill["id"] for skill in PROFILE["skills"]]
    changes = app.client.get("/api/jobs/1").json()["resume_changes"]
    assert changes
    assert not any("skill" in change["what"].casefold() for change in changes)
    after = [bullet.rstrip(".") for change in changes for bullet in change["after"]]
    assert [line for line in after if line not in " ".join(text)] == []


def test_a_pdf_gets_the_look_of_job_helper(app: AppUnderTest) -> None:
    before = warnings(app)
    app.state.profiles.upload("CV.docx", own_resumes.two_columns())
    pdf = app.folders.original_resume / "CV.pdf"
    pdf.write_bytes(b"%PDF-1.7 pretend")
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE settings SET value_json = json_set(value_json, '$.file_name', 'CV.pdf') "
            "WHERE key = 'resume'"
        )
    assert layout(app) == {"is_own": False, "problems": [NOT_WORD], "not_found": []}
    assert not any(is_own(file) for file in make(app))
    assert warnings(app) == before  # Dad knows this since he added the file.


def test_a_date_that_dad_corrected_is_not_wrong_in_new_resumes(app: AppUnderTest) -> None:
    before = warnings(app)
    upload(app, own_resumes.two_columns())
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE profiles SET data_json = ?", (json.dumps(corrected(start="2018-03")),)
        )
    name = "Operations Supervisor, Example Freight Co"
    problems = [{"kind": "dates", "name": name}]
    assert layout(app) == {"is_own": False, "problems": problems, "not_found": []}
    assert not any(is_own(file) for file in make(app))
    assert warnings(app) == [*before, STANDARD]
    # He corrects the file too and adds it again.
    fixed = Document(io.BytesIO(own_resumes.two_columns()))
    for paragraph in fixed.tables[0].rows[0].cells[1].paragraphs:
        for run in paragraph.runs:
            if "March 2019" in run.text:
                run.text = run.text.replace("2019", "2018")
    assert upload(app, own_resumes.saved(fixed)) == OWN


def test_jobs_from_before_a_new_resume_use_the_older_file(app: AppUnderTest) -> None:
    upload(app, own_resumes.two_columns())
    with app.state.db.writing() as connection:
        connection.execute("UPDATE profiles SET source_file = 'My CV.docx'")
    other = Document()
    other.add_paragraph("Sam Rivera")
    for year in range(2020, 2027):
        other.add_paragraph(f"In {year} I baked bread for a small shop in Doha, every single day.")
    assert upload(app, own_resumes.saved(other), "New.docx")["is_own"] is False
    assert all(is_own(file) for file in make(app))


def test_a_resume_may_be_as_long_as_dads_own(app: AppUnderTest, word: PretendWord) -> None:
    upload(app, own_resumes.two_columns())
    before = number_of_points(app)
    word.pages = lambda _: 4
    make(app)
    assert number_of_points(app) == before
    assert before[0] > 1


def test_a_long_resume_gets_shorter_in_the_own_look(app: AppUnderTest, word: PretendWord) -> None:
    upload(app, own_resumes.two_columns())
    word.pages = lambda document: 1 if document.name == "own.docx" else 3
    files = make(app)
    assert all(is_own(file) for file in files)
    assert number_of_points(app) == [1, 1, 1]


def test_dad_gets_a_resume_even_if_his_file_cannot_be_filled(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    logger = configure_logging(tmp_path / "logs", "app.log")
    before = warnings(app)
    upload(app, own_resumes.two_columns())

    def fail(*_: Any) -> Any:
        raise ValueError("Sam Rivera")

    monkeypatch.setattr(OwnLayout, "make", fail)
    assert not any(is_own(file) for file in make(app))
    new = warnings(app)[len(before) :]
    assert len(new) == 8
    assert new[0] == (
        "The new words for Example Logistics did not fit into your own file. "
        "So this resume has the look of Job Helper."
    )
    for handler in logger.handlers:
        handler.flush()
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "own_layout_failed" in log
    assert "Rivera" not in log


def test_other_contact_details_are_named(app: AppUnderTest) -> None:
    upload(app, own_resumes.typed_points())
    details = {**CONTACT, "phone": "+974 4444 0199", "email": "sam@new.example.com"}
    assert app.client.put("/api/contact", json=details).status_code == 200
    assert [problem["kind"] for problem in layout(app)["problems"]] == ["email", "phone"]

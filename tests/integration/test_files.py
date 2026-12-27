"""Folders and files on Dad's laptop (SPEC.md Sections 7, 14, 20 and 21.1)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from docx import Document

from jobhelper.app.documents.word import WordError
from jobhelper.app.services import files as files_module
from jobhelper.app.services.files import Files
from jobhelper.app.tour import fill_tour
from jobhelper.shared.logging import configure_logging, set_private_details
from jobhelper.shared.models import Profile, TailoredResume
from jobhelper.shared.paths import path_length
from tests.integration.app_tools import AppUnderTest, PretendWord, running_app

BATCH = "2026-12-26 Batch 01"
FIRST = "01 - Example Logistics - Operations Supervisor"
RESUME = "Resume - Sam Rivera - Example Logistics.docx"
FILES = ["Notes.docx", "Posting.txt", RESUME]
NOT_READY = "The files for this job have not been made yet."


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def word() -> PretendWord:
    return PretendWord()


@pytest.fixture
def short_path() -> Iterator[Path]:
    """As short as a real folder. The usual test folders are so deep that names are cut."""
    with TemporaryDirectory(prefix="jh") as folder:
        yield Path(folder)


@pytest.fixture
def app(short_path: Path, clock: Clock, word: PretendWord) -> Iterator[AppUnderTest]:
    """Eight imported jobs. Their files have not been made yet."""
    with running_app(short_path, clock=clock, word=word) as made:
        fill_tour(made.state)
        yield made
    set_private_details(None)


def make(app: AppUnderTest) -> None:
    app.state.files.make_waiting()


def restart(app: AppUnderTest) -> None:
    """What the app does with waiting files when it starts again."""
    state = app.state
    again = Files(
        state.db,
        state.contacts,
        state.layouts,
        state.events,
        state.folders,
        state.word,
        state.open_path,
        state.show_in_folder,
        state.space_needed_mb,
        state.clock,
    )
    again.look()


def folder(app: AppUnderTest, *parts: str) -> Path:
    return app.folders.jobs.joinpath(BATCH, *parts)


def column(app: AppUnderTest, name: str, job_id: int = 1) -> Any:
    with app.state.db.reading() as connection:
        return connection.execute(f"SELECT {name} FROM jobs WHERE id = ?", (job_id,)).fetchone()[0]


def update(app: AppUnderTest, job_id: int = 1, **values: Any) -> None:
    with app.state.db.writing() as connection:
        for name, value in values.items():
            connection.execute(f"UPDATE jobs SET {name} = ? WHERE id = ?", (value, job_id))


def saved_files(app: AppUnderTest, job_id: int = 1) -> list[tuple[str, str]]:
    with app.state.db.reading() as connection:
        rows = connection.execute(
            "SELECT kind, path FROM files WHERE job_id = ? ORDER BY id", (job_id,)
        ).fetchall()
    return [(row["kind"], row["path"]) for row in rows]


def open_item(app: AppUnderTest, what: str, job_id: int = 1) -> Any:
    return app.client.post(f"/api/jobs/{job_id}/open", json={"what": what})


def details(app: AppUnderTest, job_id: int = 1) -> dict[str, Any]:
    job: dict[str, Any] = app.client.get(f"/api/jobs/{job_id}").json()
    return job


def points(path: Path) -> list[str]:
    return [p.text for p in Document(str(path)).paragraphs if p.style.name == "List Bullet"]


# --- Creating ---


def test_the_folders_and_names_follow_the_spec(app: AppUnderTest) -> None:
    make(app)
    names = sorted(path.name for path in folder(app).iterdir())
    assert len(names) == 9
    assert (names[0], names[-1]) == (FIRST, "Batch summary.docx")
    assert sorted(path.name for path in folder(app, FIRST).iterdir()) == FILES
    assert {column(app, "files_state", n) for n in range(1, 9)} == {"ready"}
    # Saved without the main folder, which can move.
    assert saved_files(app) == [
        ("resume", f"Jobs/{BATCH}/{FIRST}/{RESUME}"),
        ("notes", f"Jobs/{BATCH}/{FIRST}/Notes.docx"),
        ("posting", f"Jobs/{BATCH}/{FIRST}/Posting.txt"),
    ]


def test_the_resume_is_the_tailored_one_with_local_contact_details(app: AppUnderTest) -> None:
    make(app)
    document = Document(str(folder(app, FIRST, RESUME)))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "sam.rivera@example.com" in text
    assert "+974 5555 0100" in text
    resume = TailoredResume.model_validate_json(column(app, "resume_json"))
    for job in resume.experience:
        for bullet in job.bullets:
            assert bullet.text.rstrip(".") in text
    # The saved resume is what the chat will use, so it stays without them.
    assert "Rivera" not in column(app, "resume_json")


def test_the_posting_is_saved_as_plain_text(app: AppUnderTest) -> None:
    make(app)
    text = folder(app, FIRST, "Posting.txt").read_bytes().decode("utf-8")
    assert text.startswith("Operations Supervisor\r\nExample Logistics, Doha, Qatar\r\nhttps://")
    saved = column(app, "description_text")
    assert " ".join(saved.split()) in " ".join(text.split())


def test_dads_version_of_the_job_does_not_change(app: AppUnderTest) -> None:
    before = details(app)
    make(app)
    after = details(app)
    assert after["updated_at"] == before["updated_at"]
    assert (before["files_state"], before["resume_path"]) == ("pending", None)
    assert (after["files_state"], after["resume_path"]) == (
        "ready",
        str(folder(app, FIRST, RESUME)),
    )


def test_nothing_is_done_twice(app: AppUnderTest) -> None:
    make(app)
    before = {path: path.stat().st_mtime_ns for path in app.folders.files_root.rglob("*")}
    make(app)
    restart(app)
    assert {p: p.stat().st_mtime_ns for p in app.folders.files_root.rglob("*")} == before


def test_a_resume_uses_the_profile_of_its_search(app: AppUnderTest) -> None:
    approved = app.state.profiles.info().approved
    assert approved is not None
    changed = json.loads(approved.data.model_dump_json())
    changed["experience"][0]["employer"] = "Another Name LLC"
    app.state.profiles.save_draft(Profile.model_validate(changed))
    app.state.profiles.approve()
    make(app)
    text = [p.text for p in Document(str(folder(app, FIRST, RESUME))).paragraphs]
    assert any(line.startswith("Example Freight Co, Doha") for line in text)


def test_long_and_forbidden_names_are_safe(app: AppUnderTest) -> None:
    update(app, company='A/S: "Very*Long|Name?" ' * 8, title="CON " * 40)
    update(app, 2, company="CON", title="...")
    make(app)
    assert column(app, "files_state") == column(app, "files_state", 2) == "ready"
    for job_id in (1, 2):
        path = details(app, job_id)["resume_path"]
        assert path_length(path) < 240
        name = Path(path).relative_to(app.folders.files_root)
        assert not set('<>:"/\\|?*') & set("".join(name.parts))


def test_a_very_deep_folder_still_works(tmp_path: Path) -> None:
    deep = tmp_path / ("d" * max(8, 150 - path_length(tmp_path)))
    deep.mkdir()
    with running_app(deep) as app:
        fill_tour(app.state)
        make(app)
        paths = [Path(details(app, n)["resume_path"]) for n in range(1, 9)]
        assert len(set(paths)) == 8
        for path in paths:
            assert path_length(path) < 240
            assert path.name.startswith("Resume")
    set_private_details(None)


# --- Interrupted and repeated work ---


def test_a_full_disk_is_tried_again_later(
    app: AppUnderTest, clock: Clock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    logger = configure_logging(tmp_path / "logs", "app.log")
    write = files_module.write_atomic

    def full(target: Path, data: bytes) -> None:
        raise OSError(28, "No space left on device", str(target))

    monkeypatch.setattr(files_module, "write_atomic", full)
    app.state.files.look()
    assert {column(app, "files_state", n) for n in range(1, 9)} == {"pending"}
    assert open_item(app, "resume").json()["error"]["message"] == NOT_READY
    assert details(app)["resume_path"] is None
    monkeypatch.setattr(files_module, "write_atomic", write)
    app.state.files.look()  # Too early.
    assert column(app, "files_state") == "pending"
    clock.now += timedelta(minutes=1)
    app.state.files.look()
    assert {column(app, "files_state", n) for n in range(1, 9)} == {"ready"}
    assert sorted(path.name for path in folder(app, FIRST).iterdir()) == FILES
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert "files_not_written" in log
    assert "Example Logistics" not in log
    assert "Rivera" not in log


@pytest.mark.parametrize("stop_at", ["mkdir", "before_write", "after_write", "before_ready"])
def test_the_app_can_close_at_any_moment(
    app: AppUnderTest, monkeypatch: pytest.MonkeyPatch, stop_at: str
) -> None:
    """After a restart there is one folder and one file of each kind, with the planned names."""

    class PowerCutError(BaseException):
        pass

    write = files_module.write_atomic

    def cut(target: Path, data: bytes) -> None:
        if stop_at == "after_write" or (stop_at == "before_ready" and target.suffix == ".txt"):
            write(target, data)
            raise PowerCutError
        if stop_at == "before_write":
            raise PowerCutError
        write(target, data)

    with monkeypatch.context() as patch:
        patch.setattr(files_module, "write_atomic", cut)
        if stop_at == "mkdir":

            def no_folder(*_: Any, **__: Any) -> None:
                raise PowerCutError

            patch.setattr(Path, "mkdir", no_folder)
        with pytest.raises(PowerCutError):
            make(app)
    restart(app)
    assert [path.name for path in app.folders.jobs.iterdir()] == [BATCH]
    assert len(list(folder(app).iterdir())) == 9
    assert sorted(path.name for path in folder(app, FIRST).iterdir()) == FILES
    assert [kind for kind, _ in saved_files(app)] == ["resume", "notes", "posting"]


def test_folders_that_dad_made_are_never_used(app: AppUnderTest) -> None:
    own = folder(app)
    own.mkdir(parents=True)
    (own / "mine.txt").write_text("mine", encoding="utf-8")
    make(app)
    assert [path.name for path in own.iterdir()] == ["mine.txt"]
    assert (app.folders.jobs / f"{BATCH} (2)" / FIRST / RESUME).is_file()


def test_an_edited_resume_is_never_replaced(app: AppUnderTest) -> None:
    make(app)
    path = folder(app, FIRST, RESUME)
    path.write_bytes(b"Dad's own version")
    update(app, files_state="pending")  # As if the app had closed just before the end.
    restart(app)
    assert path.read_bytes() == b"Dad's own version"
    assert len(list(path.parent.iterdir())) == 3


def test_one_bad_job_does_not_stop_the_others(app: AppUnderTest) -> None:
    good = column(app, "resume_json", 3)
    update(app, 3, resume_json="{}")
    make(app)
    assert [column(app, "files_state", n) for n in (2, 3, 4)] == ["ready", "failed", "ready"]
    answer = open_item(app, "resume", 3)
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "files_failed")
    update(app, 3, resume_json=good)
    app.state.files.look()  # Not again and again.
    assert column(app, "files_state", 3) == "failed"
    restart(app)
    assert column(app, "files_state", 3) == "ready"


# --- The second truth check ---


def test_what_the_worker_missed_is_corrected_and_recorded(app: AppUnderTest) -> None:
    resume = json.loads(column(app, "resume_json"))
    bullets = resume["experience"][0]["bullets"]
    bullets[0] = {"text": "Managed SAP rollout for 90 staff", "source_ids": ["E1B1"]}
    bullets[1] = {"text": "Sam Rivera reduced late dispatches by 22%", "source_ids": ["E1B2"]}
    update(app, resume_json=json.dumps(resume))
    make(app)
    found = points(folder(app, FIRST, RESUME))
    assert found[:2] == [
        "Supervised a team of 18 across two shifts.",
        "Reduced late dispatches by 22% in one year.",
    ]
    saved = json.loads(column(app, "resume_json"))["experience"][0]["bullets"]
    assert [f"{bullet['text'].rstrip('.')}." for bullet in saved] == found[: len(saved)]
    warnings = app.client.get("/api/batches/1").json()["warnings"]
    assert [w for w in warnings if "Example Logistics" in w and "your own words" in w]


def test_an_honest_batch_gets_no_new_warning(app: AppUnderTest) -> None:
    before = app.client.get("/api/batches/1").json()["warnings"]
    make(app)
    assert app.client.get("/api/batches/1").json()["warnings"] == before


# --- Two pages, when Word can count them ---


def test_a_long_resume_loses_its_oldest_points(app: AppUnderTest, word: PretendWord) -> None:
    before = json.loads(column(app, "resume_json"))["experience"]
    room = len([b for job in before for b in job["bullets"]]) - 2

    def pages(document: Path) -> int:
        return 2 if len(points(document)) - 1 <= room else 3  # One is the certificate.

    word.pages = pages
    make(app)
    after = json.loads(column(app, "resume_json"))["experience"]
    kept = [bullet["text"].rstrip(".") for job in after for bullet in job["bullets"]]
    assert len(kept) == room
    assert [job["experience_id"] for job in after] == [job["experience_id"] for job in before]
    assert after[0] == before[0]
    assert [text.rstrip(".") for text in points(folder(app, FIRST, RESUME))][:-1] == kept


def test_a_resume_that_never_fits_still_has_every_job(app: AppUnderTest, word: PretendWord) -> None:
    word.pages = lambda _: 5
    make(app)
    after = json.loads(column(app, "resume_json"))["experience"]
    assert [len(job["bullets"]) for job in after] == [1, 1, 1]


def test_a_problem_with_word_leaves_the_resume_as_it_is(
    app: AppUnderTest, word: PretendWord
) -> None:
    before = column(app, "resume_json")

    def broken(_: Path) -> int:
        raise WordError("no_answer")

    word.pages = broken
    make(app)
    assert column(app, "files_state") == "ready"
    assert column(app, "resume_json") == before


# --- Opening ---


def test_resume_and_folder_open(app: AppUnderTest) -> None:
    make(app)
    answer = open_item(app, "resume")
    assert answer.status_code == 200, answer.text
    assert answer.json()["job"]["events"][0]["kind"] == "opened_resume"
    assert answer.json()["job"]["status_id"] == "to_apply"
    count = len(answer.json()["job"]["events"])
    assert len(open_item(app, "folder").json()["job"]["events"]) == count
    assert app.shown == [folder(app, FIRST, RESUME), folder(app, FIRST)]


def test_waiting_files_do_not_open(app: AppUnderTest) -> None:
    for what in ("resume", "folder", "notes"):
        answer = open_item(app, what)
        assert (answer.status_code, answer.json()["error"]["message"]) == (409, NOT_READY)
    make(app)
    assert open_item(app, "resume", 99).status_code == 404
    assert app.shown == []


def test_a_file_that_is_gone_is_explained(app: AppUnderTest) -> None:
    make(app)
    folder(app, FIRST, RESUME).unlink()
    error = open_item(app, "resume").json()["error"]
    assert error["message"] == "This file was moved or deleted."
    job = details(app)
    assert (job["files_state"], job["resume_path"]) == ("ready", None)
    folder(app, FIRST).rename(folder(app, "elsewhere"))
    error = open_item(app, "folder").json()["error"]
    assert error["message"] == "This folder was moved or deleted."


def test_a_program_that_does_not_open_the_file_is_explained(tmp_path: Path) -> None:
    def no_program(_: Path) -> None:
        raise OSError("No application is associated with this file")

    with running_app(tmp_path, open_path=no_program) as app:
        fill_tour(app.state)
        make(app)
        answer = open_item(app, "resume")
        assert (answer.status_code, answer.json()["error"]["code"]) == (500, "not_opened")
        assert details(app)["events"][0]["kind"] == "created"
    set_private_details(None)


def test_a_path_outside_the_folder_is_never_opened(app: AppUnderTest) -> None:
    make(app)
    with app.state.db.writing() as connection:
        connection.execute("UPDATE files SET path = '../app/data/jobhelper.db' WHERE id = 1")
    assert open_item(app, "resume").status_code == 500
    assert app.shown == []


# --- PDF ---


def test_a_pdf_is_made_once_for_each_version(app: AppUnderTest, word: PretendWord) -> None:
    word.pages = lambda _: 1
    make(app)
    assert app.client.get("/api/session").json()["can_make_pdf"] is True
    resume = folder(app, FIRST, RESUME)
    answer = app.client.post("/api/jobs/1/pdf")
    assert answer.status_code == 200, answer.text
    pdf = resume.with_suffix(".pdf")
    assert app.shown == [pdf]
    assert pdf.read_bytes().startswith(b"%PDF")
    app.client.post("/api/jobs/1/pdf")
    assert app.shown == [pdf, pdf]
    # Dad changes the resume. The old PDF stays, and the new one gets its own name.
    later = pdf.stat().st_mtime + 60
    os.utime(resume, (later, later))
    app.client.post("/api/jobs/1/pdf")
    assert app.shown[-1] == resume.with_name(f"{resume.stem} (2).pdf")


def test_without_word_there_is_no_pdf(app: AppUnderTest) -> None:
    make(app)
    assert app.client.get("/api/session").json()["can_make_pdf"] is False
    answer = app.client.post("/api/jobs/1/pdf")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "no_word")


def test_a_pdf_that_can_not_be_made_leaves_nothing_behind(
    app: AppUnderTest, word: PretendWord, monkeypatch: pytest.MonkeyPatch
) -> None:
    word.pages = lambda _: 1
    make(app)

    def broken(*_: Path) -> None:
        raise WordError("com_error")

    monkeypatch.setattr(word, "save_pdf", broken)
    answer = app.client.post("/api/jobs/1/pdf")
    assert (answer.status_code, answer.json()["error"]["code"]) == (500, "pdf_failed")
    assert sorted(path.name for path in folder(app, FIRST).iterdir()) == FILES


# --- Notes and the batch summary ---


def paragraphs(path: Path) -> list[tuple[str, str]]:
    return [(p.style.name, p.text) for p in Document(str(path)).paragraphs]


def links(path: Path) -> list[str]:
    parts = Document(str(path)).part.rels.values()
    return [rel.target_ref for rel in parts if rel.is_external]


def test_the_notes_have_the_headings_of_the_spec(app: AppUnderTest) -> None:
    make(app)
    notes = folder(app, FIRST, "Notes.docx")
    lines = paragraphs(notes)
    assert [text for style, text in lines if style == "Heading 1"] == [
        "About the company",
        "About the position",
        "Why it fits",
        "Check before applying",
        "What changed in your resume",
        "Links",
    ]
    text = "\n".join(text for _, text in lines)
    assert "Example Logistics runs three warehouses" in text
    assert "May be missing: The pay is not stated" in text
    assert "so that sentence now comes first." in text
    assert links(notes) == [
        "https://example-logistics.example.com/careers/jobs/4101",
        "https://example-logistics.example.com/careers/jobs/4101?apply=1",
        "https://example-logistics.example.com",
    ]
    assert "sam.rivera" not in text


def test_the_notes_and_the_screen_show_the_same_changes(app: AppUnderTest) -> None:
    make(app)
    text = "\n".join(text for _, text in paragraphs(folder(app, FIRST, "Notes.docx")))
    changes = details(app)["resume_changes"]
    assert len(changes) == 6
    for change in changes:
        assert change["what"] in text


def test_warnings_are_never_cut_to_fit_one_page(app: AppUnderTest) -> None:
    fit = json.loads(column(app, "fit_json"))
    fit["check_first"] = [f"Warning {n}. " + "Read this with care. " * 8 for n in range(12)]
    update(app, fit_json=json.dumps(fit))
    make(app)
    text = "\n".join(text for _, text in paragraphs(folder(app, FIRST, "Notes.docx")))
    assert all(f"Warning {n}." in text for n in range(12))
    assert "more changes in Job Helper." in text


def test_an_uncertain_job_says_so_once(app: AppUnderTest) -> None:
    make(app)
    [name] = [path.name for path in folder(app).iterdir() if path.name.startswith("03")]
    text = [text for _, text in paragraphs(folder(app, name, "Notes.docx"))]
    assert [line for line in text if "still open" in line] == [
        "Check that this job is still open before you apply."
    ]


def test_the_batch_summary_lists_every_job(app: AppUnderTest) -> None:
    with app.state.db.writing() as connection:
        connection.execute("UPDATE batches SET instructions = 'Only day shifts'")
    make(app)
    summary = folder(app, "Batch summary.docx")
    lines = paragraphs(summary)
    assert lines[0] == ("Title", BATCH)
    jobs = [text for style, text in lines if style == "Heading 2"]
    assert len(jobs) == 8
    assert jobs[0] == "1. Operations Supervisor"
    assert ("Normal", "You asked for: Only day shifts") in lines
    text = "\n".join(text for _, text in lines)
    assert "Strong match. You have supervised a team of 18 across two shifts." in text
    assert "Be careful: the contact email does not belong to the company." in text
    assert "keeps your own words in 2 lines" in text
    assert len(links(summary)) == 8


def test_the_batch_summary_waits_until_every_job_has_its_files(
    app: AppUnderTest, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal = files_module.write_atomic

    def full_disk(path: Path, data: bytes) -> None:
        if path.name.startswith("Batch") or "Sample Stores" in str(path):
            raise OSError(28, "No space left on device")
        normal(path, data)

    monkeypatch.setattr(files_module, "write_atomic", full_disk)
    make(app)
    assert not folder(app, "Batch summary.docx").exists()
    update(app, 2, files_state="ready")
    make(app)  # Now only the summary itself has no room.
    assert not folder(app, "Batch summary.docx").exists()
    monkeypatch.setattr(files_module, "write_atomic", normal)
    app.state.files.look()  # Too early.
    assert not folder(app, "Batch summary.docx").exists()
    clock.now += timedelta(minutes=2)
    app.state.files.look()
    assert folder(app, "Batch summary.docx").exists()


def test_notes_open_from_the_job(app: AppUnderTest) -> None:
    make(app)
    assert open_item(app, "notes").status_code == 200
    assert app.shown == [folder(app, FIRST, "Notes.docx")]


# --- The folder view and "Create it again" ---


def tree(app: AppUnderTest) -> Any:
    return app.client.get("/api/files/tree").json()["batches"]


def test_the_view_matches_the_disk(app: AppUnderTest) -> None:
    [before] = tree(app)
    assert (before["name"], before["files"]) == (BATCH, [])
    assert before["jobs"][0]["name"] is None
    make(app)
    [batch] = tree(app)
    on_disk = {
        path.relative_to(folder(app)).as_posix()
        for path in folder(app).rglob("*")
        if path.is_file()
    }
    shown = {file["name"] for file in batch["files"]}
    shown |= {f"{job['name']}/{file['name']}" for job in batch["jobs"] for file in job["files"]}
    assert shown == on_disk
    folder(app, FIRST, "Notes.docx").unlink()
    [batch] = tree(app)
    gone = [file["name"] for file in batch["jobs"][0]["files"] if not file["exists"]]
    assert gone == ["Notes.docx"]


def file_id(app: AppUnderTest, kind: str, job: int = 0) -> int:
    [batch] = tree(app)
    files = batch["files"] if kind == "batch_summary" else batch["jobs"][job]["files"]
    return int(next(file["id"] for file in files if file["kind"] == kind))


def test_files_open_by_number_only(app: AppUnderTest) -> None:
    make(app)
    number = file_id(app, "notes")
    address = f"/api/files/{number}/open"
    assert app.client.post(address, json={"what": "file"}).status_code == 200
    assert app.client.post(address, json={"what": "folder"}).status_code == 200
    assert app.shown == app.selected == [folder(app, FIRST, "Notes.docx")]
    folder(app, FIRST, "Notes.docx").unlink()
    answer = app.client.post(address, json={"what": "file"})
    assert answer.json()["error"]["message"] == "This file was moved or deleted."
    assert app.client.post("/api/files/999/open", json={"what": "file"}).status_code == 404
    assert app.client.post(address, json={"what": "C:\\Windows"}).status_code == 422


@pytest.mark.parametrize("kind", ["resume", "notes", "posting", "batch_summary"])
def test_a_missing_file_comes_back(app: AppUnderTest, kind: str) -> None:
    make(app)
    before = saved_text(app)
    names = {"resume": RESUME, "notes": "Notes.docx", "posting": "Posting.txt"}
    path = folder(app, FIRST, names[kind]) if kind in names else folder(app, "Batch summary.docx")
    path.unlink()
    answer = app.client.post(f"/api/files/{file_id(app, kind)}/create")
    assert answer.status_code == 200
    assert saved_text(app) == before


def saved_text(app: AppUnderTest) -> dict[str, str]:
    found = {}
    for path in folder(app).rglob("*.*"):
        if path.suffix == ".docx":
            found[path.name] = "\n".join(text for _, text in paragraphs(path))
        elif path.is_file():
            found[path.name] = path.read_text(encoding="utf-8")
    return found


def test_a_whole_folder_can_come_back(app: AppUnderTest) -> None:
    make(app)
    for path in folder(app, FIRST).iterdir():
        path.unlink()
    folder(app, FIRST).rmdir()
    assert app.client.post(f"/api/files/{file_id(app, 'resume')}/create").status_code == 200
    assert [path.name for path in folder(app, FIRST).iterdir()] == [RESUME]


def test_a_file_that_is_there_is_not_made_again(app: AppUnderTest) -> None:
    make(app)
    path = folder(app, FIRST, RESUME)
    before = path.stat().st_mtime_ns
    app.client.post(f"/api/files/{file_id(app, 'resume')}/create")
    assert path.stat().st_mtime_ns == before
    assert sorted(path.name for path in folder(app, FIRST).iterdir()) == FILES


def test_an_edited_file_stays_and_the_new_one_is_called_v2(app: AppUnderTest) -> None:
    make(app)
    path = folder(app, FIRST, RESUME)
    path.write_bytes(b"Dad's own version")
    app.client.post(f"/api/files/{file_id(app, 'resume')}/create")
    assert path.read_bytes() == b"Dad's own version"
    newer = path.with_name("Resume - Sam Rivera - Example Logistics v2.docx")
    assert Document(str(newer)).paragraphs
    assert details(app)["resume_path"] == str(newer)
    names = [file["name"] for file in tree(app)[0]["jobs"][0]["files"]]
    assert {path.name, newer.name} <= set(names)


def test_a_full_disk_is_explained(app: AppUnderTest, monkeypatch: pytest.MonkeyPatch) -> None:
    make(app)
    folder(app, FIRST, "Notes.docx").unlink()

    def full_disk(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files_module, "write_atomic", full_disk)
    answer = app.client.post(f"/api/files/{file_id(app, 'notes')}/create")
    assert (answer.status_code, answer.json()["error"]["code"]) == (500, "not_saved")
    assert "disk is not full" in answer.json()["error"]["message"]


def test_the_search_page_has_a_note_on_each_job(app: AppUnderTest) -> None:
    jobs = app.client.get("/api/batches/1").json()["jobs"]
    assert len(jobs) == 8
    assert jobs[0]["reason"] == "You have supervised a team of 18 across two shifts"
    assert [job["is_verified"] for job in jobs].count(False) == 1

"""The Excel tracker (SPEC.md Sections 15 and 21.1)."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from jobhelper.app.services import excel as excel_module
from jobhelper.app.tour import fill_tour
from jobhelper.shared.logging import set_private_details
from tests.integration.app_tools import AppUnderTest, running_app

HEADER = 3


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, clock: Clock) -> Iterator[AppUnderTest]:
    with running_app(tmp_path, clock=clock) as made:
        fill_tour(made.state)
        yield made
    set_private_details(None)


@pytest.fixture
def later(app: AppUnderTest, clock: Clock) -> Callable[..., None]:
    """What the app does in the next seconds."""

    def pass_time(seconds: int = 12) -> None:
        for _ in range(seconds):
            app.state.tracker.look()
            clock.now += timedelta(seconds=1)
        app.state.tracker.look()

    return pass_time


@pytest.fixture
def tracker(app: AppUnderTest, later: Callable[..., None]) -> Path:
    later(3)
    return app.folders.tracker


Later = Callable[..., None]


def sheet(path: Path, name: str = "Jobs") -> Any:
    return load_workbook(path)[name]


def headers(jobs: Any) -> dict[str, int]:
    return {cell.value: cell.column for cell in jobs[HEADER]}


def value(path: Path, job: int, name: str) -> Any:
    jobs = sheet(path)
    [row] = [row for row in range(1, jobs.max_row + 1) if jobs.cell(row, 1).value == f"J-{job:04d}"]
    return jobs.cell(row, headers(jobs)[name]).value


def edit(path: Path, change: Callable[[Workbook], None]) -> None:
    """Dad changes something in Excel and saves."""
    book = load_workbook(path)
    change(book)
    book.save(path)
    moment = path.stat().st_mtime_ns + 1_000_000_000
    os.utime(path, ns=(moment, moment))  # Tests are faster than any clock on a disk.


def set_value(path: Path, job: int, name: str, text: Any) -> None:
    def change(book: Workbook) -> None:
        jobs = book["Jobs"]
        for row in range(HEADER + 1, jobs.max_row + 1):
            if jobs.cell(row, 1).value == f"J-{job:04d}":
                jobs.cell(row, headers(jobs)[name], text)

    edit(path, change)


def job_in_app(app: AppUnderTest, job: int = 1) -> dict[str, Any]:
    found: dict[str, Any] = app.client.get(f"/api/jobs/{job}").json()
    return found


def change_in_app(app: AppUnderTest, job: int = 1, **fields: Any) -> None:
    seen = job_in_app(app, job)["updated_at"]
    answer = app.client.patch(f"/api/jobs/{job}", json={"updated_at": seen, **fields})
    assert answer.status_code == 200


def info(app: AppUnderTest) -> dict[str, Any]:
    found: dict[str, Any] = app.client.get("/api/excel").json()
    return found


# --- The file ---


def test_the_jobs_sheet_follows_the_spec(app: AppUnderTest, tracker: Path) -> None:
    jobs = sheet(tracker)
    assert jobs["A1"].value.startswith("You can change Status and My notes here.")
    assert list(headers(jobs)) == [
        "Job ID",
        "Company",
        "Role",
        "Location",
        "Match",
        "Status",
        "My notes",
        "Applied on",
        "Follow up on",
        "Found on",
        "Job posting",
        "Resume",
        "Open in Job Helper",
        "Batch",
    ]
    first = [cell.value for cell in jobs[HEADER + 1]]
    assert first[:6] == [
        "J-0001",
        "Example Logistics",
        "Operations Supervisor",
        "Doha, Qatar",
        "Strong match",
        "To apply",
    ]
    assert first[13] == "2026-12-26 Batch 01"
    assert jobs.freeze_panes == "A4"
    [table] = jobs.tables.values()
    assert (table.ref, table.autoFilter.ref) == ("A3:N11", "A3:N11")
    assert load_workbook(tracker).sheetnames == ["Jobs", "Batches", "Lists"]


def test_the_links_open_the_posting_the_resume_and_the_job(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    assert value(tracker, 1, "Resume") == "Not ready"
    app.state.files.make_waiting()
    later()
    row = sheet(tracker)[HEADER + 1]
    links = {cell.column: cell.hyperlink.target for cell in row if cell.hyperlink}
    assert links[11] == "https://example-logistics.example.com/careers/jobs/4101"
    assert links[12].startswith("Jobs/2026-12-26%20Batch%2001/01%20-%20Example")
    assert links[13] == "jobhelper://job/1"


def test_statuses_have_a_list_and_colours(app: AppUnderTest, tracker: Path) -> None:
    book = load_workbook(tracker)
    assert book["Lists"].sheet_state == "hidden"
    labels = [row[0].value for row in book["Lists"].iter_rows()]
    assert labels[:3] == ["To apply", "Applying", "Applied"]
    [choice] = book["Jobs"].data_validations.dataValidation
    assert (choice.formula1, str(choice.sqref).split(":")[0]) == ("=JobStatuses", "F4")
    assert book.defined_names["JobStatuses"].attr_text == f"Lists!$A$1:$A${len(labels)}"
    rules = [rule for area in book["Jobs"].conditional_formatting for rule in area.rules]
    applied = next(rule for rule in rules if rule.formula == ['$F4="Applied"'])
    assert applied.dxf.font.color.rgb.endswith("0B6153")
    assert applied.dxf.fill.bgColor.rgb.endswith("DDF2EC")


def test_the_batches_sheet_shows_each_search(app: AppUnderTest, tracker: Path) -> None:
    rows = list(sheet(tracker, "Batches").iter_rows(values_only=True))
    assert rows[0] == ("Date", "Batch", "Jobs found", "Jobs selected", "Warnings")
    assert rows[1][1:4] == ("2026-12-26 Batch 01", 31, 8)
    assert "keeps your own words" in rows[1][4]


@pytest.mark.parametrize("text", ["=1+1", "+974 5555", "-5", "@name", '=HYPERLINK("http://x")'])
def test_text_is_never_a_formula(app: AppUnderTest, tracker: Path, later: Later, text: str) -> None:
    with app.state.db.writing() as connection:
        connection.execute("UPDATE jobs SET company = ? WHERE id = 1", (text,))
    change_in_app(app, note=text)
    later()
    jobs = sheet(tracker)
    for column in (2, 7):
        cell = jobs.cell(HEADER + 1, column)
        assert (cell.value, cell.data_type, cell.quotePrefix) == (text, "s", True)
    assert job_in_app(app)["note"] == text


def test_control_characters_and_long_links_do_not_break_the_file(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    long = "https://example.com/" + "a" * 2100
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE jobs SET title = ?, posting_url = ? WHERE id = 1", ("Bad\x07 name", long)
        )
    later()
    assert value(tracker, 1, "Role") == "Bad name"
    cell = sheet(tracker).cell(HEADER + 1, 11)
    assert (cell.value, cell.hyperlink) == (long, None)


def test_nothing_is_written_without_a_reason(tracker: Path, later: Later) -> None:
    before = tracker.stat().st_mtime_ns
    later(40)
    assert tracker.stat().st_mtime_ns == before


def test_changes_within_two_seconds_are_one_write(
    app: AppUnderTest, tracker: Path, later: Later, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes: list[Path] = []
    normal = excel_module.write_atomic

    def count(path: Path, data: bytes) -> None:
        writes.append(path)
        normal(path, data)

    monkeypatch.setattr(excel_module, "write_atomic", count)
    change_in_app(app, 1, status_id="applied")
    app.state.tracker.look()
    change_in_app(app, 2, status_id="interview")
    app.state.tracker.look()
    assert writes == []
    later()
    assert len(writes) == 1
    assert value(tracker, 2, "Status") == "Interview"


# --- Both directions ---


def test_a_change_in_the_app_reaches_excel(app: AppUnderTest, tracker: Path, later: Later) -> None:
    change_in_app(app, status_id="applied", note="Sent today", follow_up_on="2027-01-03")
    later()
    assert value(tracker, 1, "Status") == "Applied"
    assert value(tracker, 1, "My notes") == "Sent today"
    assert value(tracker, 1, "Applied on").date() == date(2026, 12, 26)
    assert value(tracker, 1, "Follow up on").date() == date(2027, 1, 3)


def test_a_change_in_excel_reaches_the_app(app: AppUnderTest, tracker: Path, later: Later) -> None:
    set_value(tracker, 1, "Status", "Applied")
    set_value(tracker, 1, "My notes", "Called them")
    set_value(tracker, 2, "My notes", 5000)
    later()
    job = job_in_app(app)
    assert (job["status_id"], job["note"]) == ("applied", "Called them")
    assert job["applied_on"] == "2026-12-26"
    assert {event["origin"] for event in job["events"][:2]} == {"excel"}
    assert job_in_app(app, 2)["note"] == "5000"
    # The date that the app added is now in the file too.
    assert value(tracker, 1, "Applied on").date() == date(2026, 12, 26)


def test_a_sorted_file_still_matches(app: AppUnderTest, tracker: Path, later: Later) -> None:
    def turn_around(book: Workbook) -> None:
        jobs = book["Jobs"]
        rows = [[cell.value for cell in row] for row in jobs.iter_rows(min_row=HEADER + 1)]
        for number, row in enumerate(reversed(rows), start=HEADER + 1):
            for column, item in enumerate(row, start=1):
                jobs.cell(number, column, item)
        jobs.cell(HEADER + 1, 6, "Interview")  # Now the row of job 8.

    edit(tracker, turn_around)
    later()
    assert job_in_app(app, 8)["status_id"] == "interview"
    assert job_in_app(app, 1)["status_id"] == "to_apply"
    change_in_app(app, 1, note="Mine")
    later()
    jobs = sheet(tracker)
    assert jobs.cell(HEADER + 1, 1).value == "J-0008"  # The order of Dad stays.
    links = [jobs.cell(row, 13).hyperlink.target for row in range(HEADER + 1, HEADER + 9)]
    assert links == [f"jobhelper://job/{n}" for n in range(8, 0, -1)]


def test_the_same_change_on_both_sides_is_kept(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    set_value(tracker, 1, "Status", "Applied")
    set_value(tracker, 1, "My notes", "Same words")
    change_in_app(app, status_id="applied", note="Same words")
    later()
    job = job_in_app(app)
    assert (job["status_id"], job["note"]) == ("applied", "Same words")
    assert [event["kind"] for event in job["events"]].count("status") == 1


def test_different_statuses_keep_the_one_from_the_app(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    set_value(tracker, 1, "Status", "Rejected")
    change_in_app(app, status_id="interview")
    later()
    job = job_in_app(app)
    assert job["status_id"] == "interview"
    assert value(tracker, 1, "Status") == "Interview"
    kept, tried = job["events"][:2]
    assert (tried["new_value"], tried["origin"]) == ("rejected", "excel")
    assert (kept["old_value"], kept["new_value"]) == ("rejected", "interview")
    assert kept["origin"] == "system"


def test_different_notes_are_both_kept(app: AppUnderTest, tracker: Path, later: Later) -> None:
    set_value(tracker, 1, "My notes", "From the sheet")
    change_in_app(app, note="From the app")
    later()
    both = "In Job Helper:\nFrom the app\n\nIn Excel:\nFrom the sheet"
    assert job_in_app(app)["note"] == both
    assert value(tracker, 1, "My notes") == both
    later(30)
    assert job_in_app(app)["note"] == both  # Not again and again.


def test_a_note_that_was_emptied_on_one_side_is_not_lost(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    change_in_app(app, note="First")
    later()
    set_value(tracker, 1, "My notes", None)
    change_in_app(app, note="Second")
    later()
    assert job_in_app(app)["note"] == "Second"


def test_an_empty_status_is_filled_again(app: AppUnderTest, tracker: Path, later: Later) -> None:
    set_value(tracker, 1, "Status", None)
    later()
    assert job_in_app(app)["status_id"] == "to_apply"
    assert value(tracker, 1, "Status") == "To apply"


def test_other_columns_are_not_read(app: AppUnderTest, tracker: Path, later: Later) -> None:
    set_value(tracker, 1, "Company", "Another company")
    set_value(tracker, 1, "Applied on", date(2020, 1, 1))
    later()
    assert job_in_app(app)["company"] == "Example Logistics"
    assert job_in_app(app)["applied_on"] is None


# --- New statuses ---


def test_a_new_word_becomes_a_status_only_after_a_yes(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    set_value(tracker, 1, "Status", "Waiting for reply")
    later()
    assert info(app)["new_statuses"] == ["Waiting for reply"]
    assert job_in_app(app)["status_id"] == "to_apply"
    change_in_app(app, 2, note="Another change")
    later()
    assert value(tracker, 1, "Status") == "Waiting for reply"  # Still there while he decides.
    answer = app.client.post(
        "/api/excel/statuses", json={"label": "Waiting for reply", "add": True}
    )
    assert answer.json()["new_statuses"] == []
    statuses = app.client.get("/api/statuses").json()["statuses"]
    [added] = [status for status in statuses if status["label"] == "Waiting for reply"]
    assert job_in_app(app)["status_id"] == added["id"]
    later()
    assert "Waiting for reply" in [r[0].value for r in sheet(tracker, "Lists").iter_rows()]


def test_a_refused_word_is_replaced_but_stays_in_the_history(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    set_value(tracker, 1, "Status", "Hmm")
    later()
    app.client.post("/api/excel/statuses", json={"label": "Hmm", "add": False})
    later()
    assert info(app)["new_statuses"] == []
    assert value(tracker, 1, "Status") == "To apply"
    assert "Hmm" in [event["new_value"] for event in job_in_app(app)["events"]]


def test_only_a_word_from_the_file_can_be_answered(app: AppUnderTest, tracker: Path) -> None:
    answer = app.client.post("/api/excel/statuses", json={"label": "Invented", "add": True})
    assert answer.status_code == 404


# --- Dad's own things in the file ---


def test_dads_own_rows_sheets_and_columns_stay(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    def add(book: Workbook) -> None:
        jobs = book["Jobs"]
        jobs.cell(12, 2, "My own idea")
        jobs.cell(12, 7, "Ask a friend")
        jobs.cell(HEADER, 15, "Contact person")
        jobs.cell(HEADER + 1, 15, "Mr Example")
        jobs.column_dimensions["B"].width = 55
        book.create_sheet("Private")["A1"] = "Shopping"

    edit(tracker, add)
    later()
    change_in_app(app, note="New")
    later()
    jobs = sheet(tracker)
    assert (jobs.cell(12, 2).value, jobs.cell(12, 7).value) == ("My own idea", "Ask a friend")
    assert jobs.cell(HEADER + 1, 15).value == "Mr Example"
    assert jobs.column_dimensions["B"].width == 55
    assert sheet(tracker, "Private")["A1"].value == "Shopping"
    assert len(app.client.get("/api/jobs").json()["jobs"]) == 8


def test_moved_columns_are_found(app: AppUnderTest, tracker: Path, later: Later) -> None:
    def swap(book: Workbook) -> None:
        jobs = book["Jobs"]
        for row in range(HEADER, jobs.max_row + 1):
            one, other = jobs.cell(row, 6).value, jobs.cell(row, 7).value
            jobs.cell(row, 6).value, jobs.cell(row, 7).value = other, one
        jobs.cell(HEADER + 1, 7, "Applied")

    edit(tracker, swap)
    later()
    assert job_in_app(app)["status_id"] == "applied"
    [table] = sheet(tracker).tables.values()
    assert [column.name for column in table.tableColumns][5:7] == ["My notes", "Status"]


def test_a_deleted_row_comes_back(app: AppUnderTest, tracker: Path, later: Later) -> None:
    edit(tracker, lambda book: book["Jobs"].delete_rows(HEADER + 1))
    later()
    assert value(tracker, 1, "Company") == "Example Logistics"
    assert job_in_app(app)["status_id"] == "to_apply"


def test_a_job_that_was_deleted_in_the_app_leaves_the_file(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    with app.state.db.writing() as connection:
        connection.execute("DELETE FROM jobs WHERE id = 3")
    later()
    jobs = sheet(tracker)
    codes = [jobs.cell(row, 1).value for row in range(HEADER + 1, jobs.max_row + 1)]
    assert codes == [f"J-{n:04d}" for n in (1, 2, 4, 5, 6, 7, 8)]
    links = [jobs.cell(row, 13).hyperlink.target for row in range(HEADER + 1, jobs.max_row + 1)]
    assert links == [f"jobhelper://job/{n}" for n in (1, 2, 4, 5, 6, 7, 8)]


# --- Locked, damaged and missing files ---


def lock(monkeypatch: pytest.MonkeyPatch, tracker: Path) -> None:
    def refuse(*_: Any) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(excel_module, "write_atomic", refuse)
    tracker.with_name(f"~${tracker.name}").write_bytes(b"Sam")


def test_an_open_file_is_updated_after_it_is_closed(
    app: AppUnderTest, tracker: Path, later: Later, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal = excel_module.write_atomic
    lock(monkeypatch, tracker)
    change_in_app(app, status_id="applied")
    later(4)
    assert info(app)["state"] == "open"
    assert value(tracker, 1, "Status") == "To apply"
    # Dad saves in Excel while it is still open. That is read at once.
    set_value(tracker, 2, "My notes", "Written in Excel")
    later(12)
    assert job_in_app(app, 2)["note"] == "Written in Excel"
    assert info(app)["state"] == "open"
    monkeypatch.setattr(excel_module, "write_atomic", normal)
    tracker.with_name(f"~${tracker.name}").unlink()
    later(31)
    assert info(app)["state"] == "ready"
    assert value(tracker, 1, "Status") == "Applied"
    assert value(tracker, 2, "My notes") == "Written in Excel"


def test_a_full_disk_is_not_called_open(
    app: AppUnderTest, tracker: Path, later: Later, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(excel_module, "write_atomic", full)
    change_in_app(app, status_id="applied")
    later(4)
    assert info(app)["state"] == "failed"
    assert job_in_app(app)["status_id"] == "applied"


@pytest.mark.parametrize("kind", ["rubbish", "empty", "no_headers", "column_gone"])
def test_a_damaged_file_is_kept_and_made_again(
    app: AppUnderTest, tracker: Path, later: Later, kind: str
) -> None:
    change_in_app(app, note="Safe")
    later()
    if kind == "no_headers":
        Workbook().save(tracker)
    elif kind == "column_gone":
        edit(tracker, lambda book: book["Jobs"].delete_cols(6))
    else:
        tracker.write_bytes(b"This is not a workbook" if kind == "rubbish" else b"")
    broken = tracker.read_bytes()
    later(25)
    assert value(tracker, 1, "My notes") == "Safe"
    [copy] = list(tracker.parent.glob("*damaged*.xlsx"))
    assert copy.read_bytes() == broken
    assert info(app)["kept_copy"] == copy.name
    assert job_in_app(app)["note"] == "Safe"


def test_a_missing_file_is_made_again(app: AppUnderTest, tracker: Path, later: Later) -> None:
    change_in_app(app, status_id="applied")
    later()
    tracker.unlink()
    later(15)
    assert value(tracker, 1, "Status") == "Applied"


def test_an_edit_while_the_app_was_closed_is_read_at_the_start(
    app: AppUnderTest, tracker: Path, clock: Clock
) -> None:
    set_value(tracker, 1, "Status", "Applied")
    state = app.state
    again = excel_module.Tracker(state.db, state.jobs, state.statuses, state.events, tracker, clock)
    again.look()
    assert job_in_app(app)["status_id"] == "applied"


def test_a_save_in_the_last_moment_is_not_overwritten(
    app: AppUnderTest, tracker: Path, later: Later, monkeypatch: pytest.MonkeyPatch
) -> None:
    normal = excel_module.write_tracker
    saved: list[bool] = []

    def slow(*args: Any) -> bytes:
        data = normal(*args)
        if not saved:
            saved.append(True)
            set_value(tracker, 2, "My notes", "Just now")
        return data

    monkeypatch.setattr(excel_module, "write_tracker", slow)
    change_in_app(app, status_id="applied")
    later(20)
    assert job_in_app(app, 2)["note"] == "Just now"
    assert value(tracker, 1, "Status") == "Applied"
    assert value(tracker, 2, "My notes") == "Just now"


def test_the_file_opens_from_the_app(app: AppUnderTest) -> None:
    assert app.client.post("/api/excel/open").status_code == 200
    assert app.shown == [app.folders.tracker]
    assert app.folders.tracker.exists()


def test_no_file_before_the_first_search(tmp_path: Path) -> None:
    with running_app(tmp_path) as empty:
        assert empty.client.post("/api/excel/open").status_code == 404
        assert not empty.folders.tracker.exists()


@pytest.mark.parametrize("error", [PermissionError(13, "scanned"), OSError(5, "disk")])
def test_a_note_survives_when_saving_stops_after_the_file_was_written(
    app: AppUnderTest, later: Later, monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    """Windows can refuse a file for a moment, for example while an antivirus program reads it."""
    write = excel_module.write_atomic
    look = app.state.tracker._look_at_file
    broken: list[bool] = []

    def write_and_break(path: Path, data: bytes) -> None:
        write(path, data)
        broken.append(True)

    def refuse_once() -> Any:
        if broken == [True]:
            broken.append(False)
            raise error
        return look()

    monkeypatch.setattr(excel_module, "write_atomic", write_and_break)
    monkeypatch.setattr(app.state.tracker, "_look_at_file", refuse_once)
    later(3)
    assert app.folders.tracker.exists()
    assert len(broken) == 2
    monkeypatch.undo()
    job = app.client.get("/api/jobs/1").json()
    change = {"note": "Call on Sunday", "status_id": "applied", "updated_at": job["updated_at"]}
    assert app.client.patch("/api/jobs/1", json=change).is_success
    later(45)
    job = app.client.get("/api/jobs/1").json()
    assert (job["note"], job["status_id"]) == ("Call on Sunday", "applied")
    assert value(app.folders.tracker, 1, "Status") == "Applied"


def test_an_old_file_without_a_record_never_deletes_a_note(
    app: AppUnderTest, tracker: Path, later: Later
) -> None:
    """After a power cut, the file can be newer than what the app remembers about it."""
    with app.state.db.writing() as connection:
        connection.execute("DELETE FROM excel_snapshot")
    change_in_app(app, note="Call on Sunday")
    set_value(tracker, 2, "My notes", "Written in Excel")
    later()
    assert job_in_app(app, 1)["note"] == "Call on Sunday"
    assert job_in_app(app, 2)["note"] == "Written in Excel"
    assert value(tracker, 1, "My notes") == "Call on Sunday"

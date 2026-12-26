"""Job Tracker.xlsx: how it looks and how it is read (SPEC.md Sections 15.1 and 15.3).

An existing file is changed in place. Dad's own rows, sheets and column widths stay.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation, DataValidationList
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

JOBS, BATCHES, LISTS = "Jobs", "Batches", "Lists"
EXPLANATION = "You can change Status and My notes here. Change everything else in Job Helper."
HEADERS = (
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
)
WIDTHS = (10, 26, 34, 22, 14, 16, 44, 13, 14, 13, 14, 14, 20, 21)
BATCH_HEADERS = ("Date", "Batch", "Jobs found", "Jobs selected", "Warnings")
BATCH_WIDTHS = (13, 21, 13, 15, 80)
HEADER_ROW = 3
LONGEST_LINK = 2079  # Excel repairs a file that has a longer one.
LONGEST_TEXT = 32_000
DAY = "d mmm yyyy"
# Section 10.3: text and background for each colour.
COLORS = {
    "blue": ("1E4E8C", "E6EFFA"),
    "amber": ("6B4E00", "FFF3CC"),
    "teal": ("0B6153", "DDF2EC"),
    "purple": ("5B2A86", "F1E8F9"),
    "green": ("14532D", "D5F5DF"),
    "red": ("8A1C1C", "FBE7E7"),
    "grey": ("454F4C", "E9EDEC"),
}
_JOB_ID = re.compile(r"\s*J-(\d{1,12})\s*", re.IGNORECASE)


class DamagedTrackerError(Exception):
    """The file is not a tracker that can be read."""


@dataclass(frozen=True)
class TrackerJob:
    id: int
    company: str
    title: str
    location: str
    match: str
    status: str
    note: str
    applied_on: date | None
    follow_up_on: date | None
    found_on: date
    posting_url: str
    resume: str | None  # The path below the folder that the tracker is in.
    batch: str


@dataclass(frozen=True)
class TrackerBatch:
    day: date
    name: str
    found: int
    selected: int
    warnings: Sequence[str]


@dataclass(frozen=True)
class TrackerStatus:
    label: str
    color: str
    is_offered: bool


@dataclass(frozen=True)
class TrackerContent:
    jobs: Sequence[TrackerJob]
    batches: Sequence[TrackerBatch]
    statuses: Sequence[TrackerStatus]
    deleted: frozenset[int] = frozenset()  # Jobs that must leave the file too.


@dataclass(frozen=True)
class DadsRow:
    """What Dad can change in Excel."""

    status: str
    note: str


def _cell(sheet: Worksheet, row: int, column: int) -> Cell:
    cell = sheet.cell(row, column)
    if not isinstance(cell, Cell):
        raise DamagedTrackerError("merged_cells")  # Values in them would be lost.
    return cell


def job_code(job_id: int) -> str:
    return f"J-{job_id:04d}"


def plain_text(value: object) -> str:
    """A cell as text. Excel turns some typed text into numbers, dates or yes/no."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime) and not (value.hour or value.minute or value.second):
        return value.date().isoformat()
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def written(text: str) -> str:
    """How a text looks when it is read back from the file."""
    return plain_text(ILLEGAL_CHARACTERS_RE.sub("", plain_text(text))[:LONGEST_TEXT])


# --- Reading ------------------------------------------------------------------------------


def open_tracker(data: bytes) -> Workbook:
    try:
        book = load_workbook(io.BytesIO(data))
        _columns(book)
    except DamagedTrackerError:
        raise
    except (BadZipFile, KeyError, ValueError, TypeError, AttributeError, OSError, SyntaxError) as e:
        raise DamagedTrackerError(type(e).__name__) from e
    return book


def _columns(book: Workbook) -> tuple[int, dict[str, int]]:
    """Where the headers are. Dad can move columns, or add rows above the table."""
    if JOBS not in book.sheetnames:
        raise DamagedTrackerError("no_sheet")
    sheet = book[JOBS]
    for row in range(1, min(sheet.max_row, 30) + 1):
        found = {
            plain_text(sheet.cell(row, column).value): column
            for column in range(1, min(sheet.max_column, 60) + 1)
        }
        if HEADERS[0] in found:
            if set(HEADERS) <= set(found):
                return row, {name: found[name] for name in HEADERS}
            raise DamagedTrackerError("no_column")
    raise DamagedTrackerError("no_headers")


def _rows(sheet: Worksheet, header: int, columns: dict[str, int]) -> dict[int, int]:
    """The row of each job. Rows are found by Job ID, because Dad can sort them."""
    found: dict[int, int] = {}
    for row in range(header + 1, sheet.max_row + 1):
        match = _JOB_ID.fullmatch(plain_text(sheet.cell(row, columns["Job ID"]).value))
        if match:
            found.setdefault(int(match[1]), row)  # A copied row is one of Dad's own rows.
    return found


def read_rows(book: Workbook) -> dict[int, DadsRow]:
    header, columns = _columns(book)
    sheet = book[JOBS]
    return {
        job_id: DadsRow(
            status=plain_text(sheet.cell(row, columns["Status"]).value),
            note=plain_text(sheet.cell(row, columns["My notes"]).value),
        )
        for job_id, row in _rows(sheet, header, columns).items()
    }


# --- Writing ------------------------------------------------------------------------------


def _fill(color: str) -> PatternFill:
    return PatternFill("solid", start_color=color, end_color=color)


def _put_text(cell: Cell, text: str) -> None:
    """Always as text. A posting could otherwise put a formula into Dad's file."""
    text = written(text)
    cell.value = text or None
    if text:
        cell.data_type = "s"
        cell.quotePrefix = text[0] in "=+-@"


def _put_link(cell: Cell, label: str, target: str) -> None:
    cell.hyperlink = None
    if len(target) > LONGEST_LINK:
        _put_text(cell, target)
        return
    _put_text(cell, label)
    cell.hyperlink = target
    cell.font = Font(color="0B6153", underline="single")


def _put_day(cell: Cell, day: date | None) -> None:
    cell.value = day
    cell.number_format = DAY


def _put_headers(sheet: Worksheet, row: int, names: Sequence[str]) -> None:
    for column, name in enumerate(names, start=1):
        cell = sheet.cell(row, column, name)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _fill("0B6153")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[row].height = 30


def _set_widths(sheet: Worksheet, widths: Sequence[int]) -> None:
    for column, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width


def _new_book() -> Workbook:
    book = Workbook()
    del book[book.sheetnames[0]]
    sheet = book.create_sheet(JOBS)
    sheet["A1"] = EXPLANATION
    sheet["A1"].font = Font(italic=True, color="52615C")
    _put_headers(sheet, HEADER_ROW, HEADERS)
    _set_widths(sheet, WIDTHS)
    sheet.freeze_panes = sheet.cell(HEADER_ROW + 1, 1)
    return book


def _write_job(sheet: Worksheet, row: int, columns: dict[str, int], job: TrackerJob) -> None:
    def cell(name: str) -> Cell:
        found = _cell(sheet, row, columns[name])
        found.alignment = Alignment(vertical="top", wrap_text=name in ("Role", "My notes"))
        return found

    texts = {
        "Job ID": job_code(job.id),
        "Company": job.company,
        "Role": job.title,
        "Location": job.location,
        "Match": job.match,
        "Status": job.status,
        "My notes": job.note,
        "Batch": job.batch,
    }
    for name, text in texts.items():
        _put_text(cell(name), text)
    _put_day(cell("Applied on"), job.applied_on)
    _put_day(cell("Follow up on"), job.follow_up_on)
    _put_day(cell("Found on"), job.found_on)
    _put_link(cell("Job posting"), "Open posting", job.posting_url)
    _put_link(cell("Open in Job Helper"), "Open job", f"jobhelper://job/{job.id}")
    if job.resume:
        _put_link(cell("Resume"), "Open resume", quote(job.resume))
    else:
        cell("Resume").hyperlink = None
        _put_text(cell("Resume"), "Not ready")


def _last_used_row(sheet: Worksheet, header: int) -> int:
    for row in range(sheet.max_row, header, -1):
        if any(plain_text(cell.value) for cell in sheet[row]):
            return row
    return header


def _delete_jobs(sheet: Worksheet, rows: dict[int, int], deleted: frozenset[int]) -> None:
    for row in sorted((rows[job_id] for job_id in deleted & rows.keys()), reverse=True):
        sheet.delete_rows(row)
    for line in sheet.iter_rows():
        for cell in line:
            if isinstance(cell, Cell) and cell.hyperlink:
                cell.hyperlink.ref = cell.coordinate  # The row can be another one now.


def _write_table(sheet: Worksheet, header: int, columns: dict[str, int], last: int) -> None:
    left, right = min(columns.values()), max(columns.values())
    place = f"{get_column_letter(left)}{header}:{get_column_letter(right)}{max(last, header + 1)}"
    table = next(iter(sheet.tables.values()), None)
    if table is None:
        table = Table(displayName="JobTracker", ref=place)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
        sheet.add_table(table)
    names = [plain_text(sheet.cell(header, n).value) for n in range(left, right + 1)]
    if [column.name for column in table.tableColumns] != names:
        table.tableColumns = []  # Made again from the headers when the file is saved.
    table.ref = place
    table.sortState = None  # It belongs to the old size.
    if table.autoFilter is not None:
        table.autoFilter.ref = place


def _write_statuses(
    book: Workbook, header: int, columns: dict[str, int], last: int, content: TrackerContent
) -> None:
    lists = book[LISTS] if LISTS in book.sheetnames else book.create_sheet(LISTS)
    lists.sheet_state = "hidden"
    lists.delete_rows(1, lists.max_row)
    offered = [status.label for status in content.statuses if status.is_offered]
    for row, label in enumerate(offered, start=1):
        _put_text(_cell(lists, row, 1), label)
    book.defined_names["JobStatuses"] = DefinedName(
        "JobStatuses", attr_text=f"{LISTS}!$A$1:$A${len(offered)}"
    )
    sheet = book[JOBS]
    letter = get_column_letter(columns["Status"])
    # Some spare rows, so that the list is also there for a row that Dad adds.
    place = f"{letter}{header + 1}:{letter}{last + 200}"
    choice = DataValidation("list", formula1="=JobStatuses", allow_blank=True)
    choice.errorStyle = "warning"  # A new word is allowed. The app asks Dad about it.
    choice.showErrorMessage = True
    choice.errorTitle = "New status"
    choice.error = "This status is new. Job Helper will ask you if you want to add it."
    choice.add(place)
    sheet.data_validations = DataValidationList(dataValidation=[choice])
    sheet.conditional_formatting = ConditionalFormattingList()
    for status in content.statuses:
        ink, paper = COLORS[status.color]
        name = status.label.replace('"', '""')
        sheet.conditional_formatting.add(
            place,
            FormulaRule(  # type: ignore[no-untyped-call]
                formula=[f'${letter}{header + 1}="{name}"'],
                font=Font(color=ink, bold=True),
                fill=PatternFill(bgColor=paper),
            ),
        )


def _write_batches(book: Workbook, batches: Sequence[TrackerBatch]) -> None:
    if BATCHES in book.sheetnames:
        sheet = book[BATCHES]
        sheet.delete_rows(1, sheet.max_row)
    else:
        sheet = book.create_sheet(BATCHES, 1)
        _set_widths(sheet, BATCH_WIDTHS)
        sheet.freeze_panes = "A2"
    _put_headers(sheet, 1, BATCH_HEADERS)
    for row, batch in enumerate(batches, start=2):
        values: list[Any] = [batch.day, batch.name, batch.found, batch.selected]
        for column, value in enumerate(values, start=1):
            sheet.cell(row, column, value).alignment = Alignment(vertical="top")
        sheet.cell(row, 1).number_format = DAY
        warnings = _cell(sheet, row, 5)
        _put_text(warnings, "\n".join(batch.warnings))
        warnings.alignment = Alignment(vertical="top", wrap_text=True)


def write_tracker(book: Workbook | None, content: TrackerContent) -> bytes:
    """Puts the app's data into Dad's file, or into a new one."""
    book = book or _new_book()
    header, columns = _columns(book)
    sheet = book[JOBS]
    _delete_jobs(sheet, _rows(sheet, header, columns), content.deleted)
    rows = _rows(sheet, header, columns)
    last = _last_used_row(sheet, header)
    for job in content.jobs:
        row = rows.get(job.id)
        if row is None:
            last += 1
            row = last
        _write_job(sheet, row, columns, job)
    _write_table(sheet, header, columns, last)
    _write_statuses(book, header, columns, last, content)
    _write_batches(book, content.batches)
    file = io.BytesIO()
    book.save(file)
    return file.getvalue()

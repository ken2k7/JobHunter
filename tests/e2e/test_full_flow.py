"""The whole way from the first start to an answered question (SPEC.md Section 21.3)."""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from playwright.sync_api import Page, expect

from tests.e2e.tools import ROOT, Program, Screen, check_page, open_browser, running, until

RESUME = ROOT / "fixtures" / "sample_person" / "resume_detailed.docx"
FIRST = "Operations Supervisor"
NOTE = "Call them on Sunday about the shift times"
QUESTION = "What should I write about my experience?"
WISH = "Please add that I repaired 9 forklifts"
HEADER = 3


def press(page: Page, name: str) -> None:
    page.get_by_role("button", name=name, exact=True).click()


def heading(page: Page, name: str) -> None:
    expect(page.get_by_role("heading", level=1, name=name)).to_be_visible()


def cells(program: Program) -> dict[str, object]:
    """The first job as Excel shows it."""
    path = program.files / "Job Tracker.xlsx"
    try:  # A copy, because the app waits while another program has the file open.
        book = load_workbook(BytesIO(path.read_bytes()))
    except (FileNotFoundError, PermissionError):  # The app is just replacing it.
        return {}
    try:
        jobs = book["Jobs"]
        names = {cell.value: cell.column for cell in jobs[HEADER]}
        for row in range(HEADER + 1, jobs.max_row + 1):
            if jobs.cell(row, names["Role"]).value == FIRST:
                return {str(name): jobs.cell(row, column).value for name, column in names.items()}
    finally:
        book.close()
    return {}


def change_in_excel(program: Program, status: str) -> None:
    path = program.files / "Job Tracker.xlsx"
    book = load_workbook(path)
    jobs = book["Jobs"]
    names = {cell.value: cell.column for cell in jobs[HEADER]}
    for row in range(HEADER + 1, jobs.max_row + 1):
        if jobs.cell(row, names["Role"]).value == FIRST:
            jobs.cell(row, names["Status"]).value = status
    book.save(path)
    book.close()


def set_up(page: Page) -> None:
    """Steps 1 and 2: Sam's resume, and an approved profile."""
    heading(page, "Welcome to Job Helper")
    check_page(page, "welcome")
    press(page, "Next")
    heading(page, "Add your resume")
    page.get_by_label("Choose your resume").set_input_files(RESUME)
    expect(page.get_by_text("Your resume: resume_detailed.docx")).to_be_visible()
    check_page(page, "resume")
    press(page, "Next")
    heading(page, "Check your contact details")
    expect(page.get_by_label("Full name")).to_have_value("Sam Rivera")
    check_page(page, "contact")
    press(page, "Next")
    heading(page, "Check what will be sent")
    text = page.get_by_role("region", name="The text that will be sent")
    expect(text).to_contain_text("[NAME]")
    expect(text).not_to_contain_text("Rivera")
    check_page(page, "preview")
    press(page, "Send this text")
    heading(page, "Check your profile")
    press(page, "Approve profile")
    heading(page, "What are you looking for?")
    page.get_by_label("Job title", exact=True).fill(FIRST)
    press(page, "Add job title")
    page.get_by_label("Country", exact=True).first.fill("Qatar")
    page.get_by_label("Country", exact=True).first.press("Tab")
    expect(page.get_by_text("Saved", exact=True).first).to_be_visible()
    check_page(page, "looking for")
    press(page, "Next")
    heading(page, "Companies to check")
    press(page, "Find companies for me")
    expect(page.get_by_text(re.compile("^New searches check"))).to_be_visible(timeout=60_000)
    check_page(page, "companies")
    press(page, "Next")
    heading(page, "AI chat")
    press(page, "Next")
    heading(page, "You are ready")
    check_page(page, "ready")


def ask(page: Page, question: str) -> None:
    """Step 7. The answer arrives in pieces, so the first piece must be there before the end."""
    page.get_by_label("Your question").fill(question)
    press(page, "Send")
    expect(page.get_by_role("button", name="Stop", exact=True)).to_be_visible()
    expect(page.get_by_text(question)).to_be_visible()
    expect(page.get_by_role("button", name="Copy", exact=True).first).to_be_visible()
    expect(page.get_by_role("button", name="Stop", exact=True)).to_have_count(0)


def change_together(page: Page) -> None:
    """The same wish for two resumes, and then one of them goes back."""
    page.get_by_role("link", name="Change resumes").click()
    heading(page, "Change several resumes")
    for company in ("Sample Stores", "Fictional Foods"):
        page.get_by_role("checkbox", name=re.compile(company)).check()
    page.get_by_label("Your question").fill(WISH)
    press(page, "Send")
    expect(page.get_by_text("I changed your resume")).to_have_count(2, timeout=30_000)
    check_page(page, "several resumes")
    page.get_by_role("button", name=re.compile("^Undo the change for .*Fictional Foods")).click()
    expect(page.get_by_text("You took this change back.")).to_have_count(1)
    page.get_by_role("link", name="Jobs", exact=True).click()
    heading(page, "Jobs")


def first_visit(page: Page, program: Program) -> None:
    set_up(page)
    press(page, "Find new jobs")  # 3
    page.get_by_label("Anything special this time?").fill("Only day shifts, please")
    check_page(page, "question before a search")
    press(page, "Start the search")
    heading(page, "Jobs")
    expect(page.get_by_text("8 jobs", exact=True)).to_be_visible(timeout=90_000)  # 4
    expect(page.get_by_role("row")).to_have_count(9)
    check_page(page, "jobs")

    page.get_by_role("button", name=re.compile(f"^Open {FIRST}")).first.click()  # 5
    expect(page.get_by_role("heading", name=FIRST).first).to_be_visible()
    check_page(page, "job details")
    for tab in ("Job posting", "History", "Resume changes"):
        page.get_by_role("tab", name=tab).click()
        expect(page.get_by_role("tab", name=tab)).to_have_attribute("aria-selected", "true")
        check_page(page, tab)
    changes = page.get_by_role("tabpanel")
    expect(changes.get_by_text("Before").first).to_be_visible()
    expect(changes.get_by_text("After").first).to_be_visible()

    page.get_by_label("My notes").fill(NOTE)  # 8
    page.get_by_label("My notes").press("Tab")
    press(page, "Back to jobs")
    row = page.get_by_role("row").filter(has_text="Example Logistics")
    row.get_by_role("combobox").select_option(label="Applied")
    expect(page.get_by_text(re.compile('is now "Applied"'))).to_be_visible()

    row.get_by_text(FIRST).first.click(button="right")  # 6
    check_page(page, "menu", '[role="menu"]')
    with page.expect_popup() as opened:
        page.get_by_role("menuitem", name="Ask about this job").click()
    chat = opened.value
    expect(chat).to_have_title(re.compile(f"^Ask about: {FIRST}"))
    ask(chat, QUESTION)  # 7
    check_page(chat, "chat")
    chat.get_by_label("Your question").fill(WISH)
    press(chat, "Send")
    expect(chat.get_by_text("I changed your resume")).to_be_visible(timeout=30_000)
    expect(chat.get_by_text("Repaired 9 forklifts").first).to_be_visible()
    check_page(chat, "chat with a change")
    change_together(page)

    shown = until(  # 9
        lambda: (found := cells(program)).get("Status") == "Applied" and found,
        what="the update of the Excel file",
    )
    assert NOTE in shown.values(), f"{shown} {program.log()}"
    change_in_excel(program, "Interview")  # 10
    expect(row.get_by_role("combobox").locator("option:checked")).to_have_text("Interview")


def second_visit(page: Page) -> None:
    expect(page.get_by_text("8 jobs", exact=True)).to_be_visible()
    row = page.get_by_role("row").filter(has_text="Example Logistics")
    expect(row.get_by_role("combobox").locator("option:checked")).to_have_text("Interview")
    row.get_by_role("button", name=re.compile("^Open ")).first.click()
    expect(page.get_by_label("My notes")).to_have_value(NOTE)
    page.get_by_role("tab", name="History").click()
    expect(page.get_by_text("Changed in Excel").first).to_be_visible()
    page.goto(page.url.split("/jobs")[0] + "/windows/chat/1")
    expect(page.get_by_text(QUESTION)).to_be_visible()


def test_the_whole_flow_with_sample_data() -> None:
    options = ("--mode", "standalone", "--engine", "mock")
    with (
        TemporaryDirectory(prefix="jh", ignore_cleanup_errors=True) as folder,
        open_browser() as browser,
    ):
        data = Path(folder)
        with running(data, *options) as program, Screen(browser, program) as screen:
            first_visit(screen.page, program)
        with running(data, *options) as program, Screen(browser, program) as screen:  # 11
            second_visit(screen.page)
            assert program.problems() == ""
        resumes = list((data / "files" / "Jobs").rglob("Resume - Sam Rivera - *.docx"))
        # Two jobs have a second file, and one that went back has a third.
        assert len(resumes) == 8 + 1 + 1 + 2
        assert sum(path.stem.endswith(" v2") for path in resumes) == 3

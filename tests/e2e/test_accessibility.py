"""Contrast, keyboard use and Windows scaling in a real browser (SPEC.md Section 17.9)."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.tools import Program, Screen, check_page, check_width, open_browser, running

FIRST = "Operations Supervisor"
PLACES = {
    "jobs": "/jobs",
    "job details": "/jobs/1",
    "files": "/batches",
    "profile": "/profile",
    "what I look for": "/profile/looking-for",
    "companies": "/profile/companies",
    "contact details": "/profile/contact",
    "settings": "/settings",
    "chat": "/windows/chat/1",
    "chat with a change": "/windows/chat/3",
    "several resumes": "/together",
    "setup": "/setup",
    "a wrong address": "/nothing",
}


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with open_browser() as opened:
        yield opened


@pytest.fixture(scope="module")
def program() -> Iterator[Program]:
    """The eight sample jobs of "Look around", with the largest text."""
    with (
        TemporaryDirectory(prefix="jh", ignore_cleanup_errors=True) as folder,
        running(Path(folder), "--look-around") as started,
    ):
        origin, _, token = started.address.partition("/#token=")
        with httpx.Client(base_url=origin, headers={"Authorization": f"Bearer {token}"}) as api:
            assert api.put("/api/settings", json={"text_size": "extra_large"}).is_success
            wait_for_the_files(api, 3, 4, 5)
            ask_for_a_change(api, 3)
            ask_for_a_change(api, 0, jobs=[4, 5])
        yield started


def wait_for_the_files(api: httpx.Client, *jobs: int) -> None:
    """They are made after the start, one job after the other."""
    limit = time.monotonic() + 60
    while not all(api.get(f"/api/jobs/{job}").json()["resume_path"] for job in jobs):
        assert time.monotonic() < limit, "the files were not made"
        time.sleep(0.1)


def ask_for_a_change(api: httpx.Client, chat: int, **more: object) -> None:
    question = {"text": "Please add that I repaired 9 forklifts", **more}
    answer = api.post(f"/api/chats/{chat}/messages", json=question, timeout=60)
    assert answer.is_success, answer.text
    changes = api.get(f"/api/chats/{chat}").json()["messages"][-1]["changes"]
    assert {change["state"] for change in changes} == {"done"}, [
        (c["state"], c["problem"], c["not_done"]) for c in changes
    ]


def go(page: Page, place: str) -> None:
    page.evaluate("(path) => { history.pushState({}, '', path); }", place)
    page.reload()
    expect(page.get_by_role("heading").first).to_be_visible()


@pytest.mark.parametrize("scale", [1, 1.5, 2])
def test_every_screen_at_every_windows_scale(
    browser: Browser, program: Program, scale: float
) -> None:
    """A small laptop screen of 1366 x 768 with Extra large text."""
    size = {"width": round(1366 / scale), "height": round(700 / scale)}
    found: list[str] = []
    with Screen(browser, program, viewport=size, device_scale_factor=scale) as screen:
        expect(screen.page.get_by_role("heading", level=1)).to_be_visible()
        for name, place in PLACES.items():
            go(screen.page, place)
            for check in (check_page, check_width):
                try:
                    check(screen.page, name)
                except AssertionError as error:
                    found.append(str(error))
    assert not found, "\n\n".join(found)


def test_high_contrast_keeps_the_focus_visible(browser: Browser, program: Program) -> None:
    with Screen(browser, program, forced_colors="active") as screen:
        page = screen.page
        link = page.get_by_role("link", name="Settings")
        link.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        outline = link.evaluate("(node) => getComputedStyle(node).outlineStyle")
        assert outline != "none"


def test_the_main_flow_without_a_mouse(browser: Browser, program: Program) -> None:
    with Screen(browser, program) as screen:
        page = screen.page
        keys = page.keyboard

        def tab_to(role: str, name: re.Pattern[str]) -> None:
            wanted = page.get_by_role(role, name=name).first  # type: ignore[arg-type]
            expect(wanted).to_be_visible()
            for _ in range(60):
                if wanted.evaluate("(node) => node === document.activeElement"):
                    return
                keys.press("Tab")
            pytest.fail(f"The Tab key does not reach {name.pattern}")

        tab_to("link", re.compile("Skip to the main content"))
        keys.press("Enter")
        opener = re.compile(f"^Open {FIRST}")
        tab_to("button", opener)
        keys.press("Enter")
        expect(page.get_by_role("tab", name="Overview")).to_be_visible()
        tab_to("tab", re.compile("Overview"))
        keys.press("ArrowRight")
        expect(page.get_by_role("tab", name="Resume changes")).to_be_focused()
        keys.press("Escape")
        expect(page.get_by_role("tab", name="Overview")).to_have_count(0)
        expect(page.get_by_role("button", name=opener).first).to_be_focused()

        tab_to("button", re.compile(f"^More for {FIRST}"))
        keys.press("Enter")
        expect(page.get_by_role("menu")).to_be_visible()
        expect(page.get_by_role("menuitem").first).to_be_focused()
        keys.press("Escape")
        expect(
            page.get_by_role("button", name=re.compile(f"^More for {FIRST}")).first
        ).to_be_focused()

        keys.press("Shift+F10")
        expect(page.get_by_role("menu")).to_be_visible()
        with page.expect_popup() as opened:
            page.get_by_role("menuitem", name="Ask about this job").press("Enter")
        chat = opened.value
        chat.get_by_label("Your question").focus()
        chat.keyboard.type("What should I write here?")
        chat.keyboard.press("Enter")
        answer = chat.get_by_role("button", name="Copy", exact=True).first
        expect(answer).to_be_visible()
        expect(chat.get_by_label("Your question")).to_be_focused()

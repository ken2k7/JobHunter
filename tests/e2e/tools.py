"""Starts the real program and uses it in a real browser, like Dad would."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from jobhelper.shared.engines.claude import INSTEAD
from jobhelper.worker.verify.browser import installed_channel

ROOT = Path(__file__).parents[2]
BUILT_UI = ROOT / "ui" / "dist" / "index.html"
AXE = ROOT / "ui" / "node_modules" / "axe-core" / "axe.min.js"
# The real password store, the real browser and the real Claude Code are never touched.
ENVIRONMENT = {
    **os.environ,
    "BROWSER": "true",
    "PYTHONUTF8": "1",
    "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
    INSTEAD: json.dumps(["no-claude"]),
}
#: The rules of WCAG 2.2 AA (Section 17.9). ``best-practice`` finds more, such as heading order.
RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]


def program_command(setting: str, part: str) -> list[str]:
    """The setting names an installed program, to test that one and not the source code."""
    installed = os.environ.get(setting)
    return [installed] if installed else [sys.executable, "-m", f"jobhelper.{part}.main"]


def until(condition: Callable[[], Any], seconds: float = 20, what: str = "this") -> Any:
    limit = time.monotonic() + seconds
    while True:
        if found := condition():
            return found
        assert time.monotonic() < limit, f"{what} did not happen in {seconds} seconds"
        time.sleep(0.1)


class Program:
    """``jobhelper --no-window``. It runs on its own, so a restart is a real restart."""

    def __init__(self, data: Path, *options: str, claude: str | None = None) -> None:
        self.files = data / "files"
        self._data = data
        self._options = options
        self._environment = {**ENVIRONMENT, **({INSTEAD: claude} if claude else {})}
        self._process: subprocess.Popen[str] | None = None
        self._errors = data / "errors.txt"
        self.address = ""

    def start(self) -> None:
        command = [*program_command("JOBHELPER_PROGRAM", "app"), "--no-window"]
        self._data.mkdir(parents=True, exist_ok=True)
        with self._errors.open("a", encoding="utf-8") as errors:
            self._process = subprocess.Popen(
                [*command, "--data", str(self._data), *self._options],
                stdout=subprocess.PIPE,
                stderr=errors,
                stdin=subprocess.DEVNULL,
                text=True,
                cwd=ROOT,
                env=self._environment,
            )
        assert self._process.stdout is not None
        line = self._process.stdout.readline()
        found = re.search(r"http://127\.0\.0\.1:\d+/#token=\S+", line)
        assert found, f"the program did not start: {line} {self.problems()}"
        self.address = found[0]

    def log(self) -> str:
        """The last lines. Tests only use made-up people."""
        lines = [line for path in self._data.rglob("app.log") for line in path.open("r")]
        return "".join(lines[-40:])

    def problems(self) -> str:
        return self._errors.read_text(encoding="utf-8") if self._errors.exists() else ""

    def stop(self) -> None:
        if self._process is None:
            return
        self._process.terminate()  # Like a power cut. Everything must be saved already.
        self._process.wait(30)
        if self._process.stdout is not None:
            self._process.stdout.close()
        self._process = None


@contextmanager
def running(data: Path, *options: str, claude: str | None = None) -> Iterator[Program]:
    program = Program(data, *options, claude=claude)
    program.start()
    try:
        yield program
    finally:
        program.stop()


@contextmanager
def open_browser() -> Iterator[Browser]:
    """In GitHub Actions a missing part is a failure and not a skipped test."""
    must_run = "CI" in os.environ
    channel = installed_channel()
    if not BUILT_UI.is_file() or not AXE.is_file() or channel is None:
        assert not must_run, "The interface or the browser is missing"
        pytest.skip('Needs Edge or Chrome, and "npm --prefix ui run build"')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel=channel,
            headless=True,
            # Tests must not touch the internet, and nor must the page.
            args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"],
        )
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def running_worker(data: Path, exchange: Path) -> Iterator[None]:
    """The other laptop: ``jobhelper-worker`` as its own program."""
    command = [*program_command("JOBHELPER_WORKER", "worker"), "--no-window", "--engine", "mock"]
    process = subprocess.Popen(
        [*command, "--data", str(data), "--exchange", str(exchange)],
        stdin=subprocess.DEVNULL,
        cwd=ROOT,
        env=ENVIRONMENT,
    )
    try:
        yield
        assert process.poll() is None, "the worker stopped by itself"
    finally:
        process.terminate()
        process.wait(30)


class Screen:
    """One browser with everything that went wrong in it."""

    def __init__(self, browser: Browser, program: Program, **options: Any) -> None:
        self.context: BrowserContext = browser.new_context(
            **{"viewport": {"width": 1280, "height": 800}, "reduced_motion": "reduce", **options}
        )
        self.context.set_default_timeout(10_000)
        self.problems: list[str] = []
        self.context.on("page", self._watch)
        self.page: Page = self.context.new_page()
        self.page.goto(program.address)

    def _watch(self, page: Page) -> None:
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        page.on("console", self._listen)
        page.on("request", self._check_address)

    def _listen(self, message: Any) -> None:
        # A lost connection is expected while the program restarts.
        if message.type == "error" and "ERR_CONNECTION" not in message.text:
            self.problems.append(f"{message.text} {message.location['url']}")

    def _check_address(self, request: Any) -> None:
        if not request.url.startswith(("http://127.0.0.1:", "data:", "blob:")):
            self.problems.append(f"The page asked for {request.url}")

    def __enter__(self) -> Screen:
        return self

    def __exit__(self, kind: object, *_: object) -> None:
        if kind is not None:  # Only sample data is ever shown here.
            for page in self.context.pages:
                print(f"--- {page.url}\n{page.locator('body').inner_text()}")  # noqa: T201
            print(self.problems)  # noqa: T201
        self.context.close()
        if kind is None:
            assert not self.problems, self.problems


def check_page(page: Page, name: str, part: str = "body") -> None:
    """Contrast, labels, target size and more, measured on the page that Dad sees."""
    cdp = page.context.new_cdp_session(page)
    try:  # This way the security policy of the page stays as it is.
        cdp.send("Runtime.evaluate", {"expression": AXE.read_text(encoding="utf-8")})
        rules = json.dumps({"runOnly": RULES, "resultTypes": ["violations"]})
        answer = cdp.send(
            "Runtime.evaluate",
            {
                "expression": f"axe.run({json.dumps(part)}, {rules})"
                ".then((result) => JSON.stringify(result.violations))",
                "awaitPromise": True,
                "returnByValue": True,
            },
        )
    finally:
        cdp.detach()
    assert "exceptionDetails" not in answer, answer
    found = [
        f"{rule['id']}: {node['target']} {node.get('failureSummary', '')}"
        for rule in json.loads(answer["result"]["value"])
        for node in rule["nodes"]
    ]
    assert not found, f"{name}:\n" + "\n".join(found)


def check_width(page: Page, name: str) -> None:
    """Nothing may be cut off at the side or need sideways scrolling (WCAG 1.4.10)."""
    extra = page.evaluate(
        "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert extra <= 0, f"{name} is {extra} pixels too wide"

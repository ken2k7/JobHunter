"""The real page and the real scripts of pywebview, in a browser without a window."""

from __future__ import annotations

import json
import queue
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from typing import Any

import pytest
import webview
from playwright.sync_api import Error, Page, sync_playwright
from webview.util import inject_pywebview, js_bridge_call

from jobhelper.worker.verify.browser import installed_channel
from jobhelper.worker.window.bridge import Endpoint
from jobhelper.worker.window.page import build_page

# WebView2 gives this function to a page. pywebview sends every call through it.
_MESSAGES = """
window.chrome = window.chrome ?? {};
window.chrome.webview = { postMessage: (message) => window.toPython(JSON.stringify(message)) };
"""


class PageBench:
    """Stands in for WebView2. Its scripts are held to the page's security policy as well."""

    def __init__(self, page: Page, bridge: Any) -> None:
        self.page = page
        self.problems: list[str] = []
        self._scripts: queue.Queue[tuple[str, Future[Any]]] = queue.Queue()
        self._cdp = page.context.new_cdp_session(page)
        # Only an object. pywebview shows nothing before ``webview.start``.
        self._window: Any = webview.create_window(
            "x", html="x", js_api=Endpoint(bridge), text_select=True, zoomable=True
        )
        self._window.gui = self
        self._window.evaluate_js = self._window.run_js
        self.renderer = "edgechromium"
        page.on("console", self._listen)
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        page.expose_function("toPython", self._message)
        page.add_init_script(_MESSAGES)
        page.goto("about:blank")
        page.set_content(build_page())
        self._window.js_api_endpoint = None
        inject_pywebview("edgechromium", self._window)

    def _listen(self, message: Any) -> None:
        if message.type == "error":
            self.problems.append(message.text)

    def _message(self, text: str) -> None:
        name, value, call_id = json.loads(text)
        js_bridge_call(self._window, name, json.loads(value), call_id)

    def evaluate_js(self, script: str, _uid: str, _parse: bool = False) -> Any:
        """pywebview calls this from its own threads. The browser belongs to the test's thread."""
        answer: Future[Any] = Future()
        self._scripts.put((script, answer))
        return answer.result(30)

    def _run_scripts(self) -> None:
        while True:
            try:
                script, answer = self._scripts.get_nowait()
            except queue.Empty:
                return
            options = {"expression": script, "allowUnsafeEvalBlockedByCSP": False}
            result = self._cdp.send("Runtime.evaluate", options)
            if "exceptionDetails" in result:
                self.problems.append(str(result["exceptionDetails"]))
            answer.set_result(None)

    def until(self, condition: Callable[[], Any], seconds: float = 15) -> None:
        limit = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < limit, f"this did not happen in time {self.problems}"
            self._run_scripts()
            self.page.wait_for_timeout(10)

    def text(self, selector: str) -> str:
        return " ".join(self.page.inner_text(selector).split())

    def close(self) -> None:
        self.page.close()
        while not self._scripts.empty():
            self._scripts.get_nowait()[1].set_result(None)
        webview.windows.remove(self._window)


@contextmanager
def open_page(bridge: Any, width: int = 940, height: int = 820) -> Iterator[PageBench]:
    channel = installed_channel()
    if channel is None:
        pytest.skip("Neither Edge nor Chrome is installed")
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel=channel, headless=True)
        except Error:
            pytest.skip("The browser does not start here")
        page = browser.new_page(viewport={"width": width, "height": height})
        bench = PageBench(page, bridge)
        try:
            yield bench
        finally:
            bench.close()
            browser.close()

"""Edge, or else Chrome, for pages that need JavaScript (SPEC.md Sections 5 and 11.3).

The browser cannot reach the network. Every request is answered by the safe fetcher, so the
address checks also cover redirects and scripts inside the page.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from jobhelper.worker.sources.web import FetchError
from jobhelper.worker.verify.fetch import USER_AGENT, BrowserFetch

if TYPE_CHECKING:
    from playwright.async_api import Route

NO_PROXY_ANSWERS = "http://127.0.0.1:9"  # Nothing listens here, so direct requests fail.
FILES_PER_PAGE = 150
BYTES_PER_PAGE = 25 * 1024 * 1024
SETTLE_MS = 1500
_SKIPPED = {"image", "media", "font", "websocket", "eventsource", "manifest", "ping"}
_SENT = {"accept", "content-type", "origin", "referer", "x-requested-with"}
_DROPPED = {
    *("content-encoding", "content-length", "transfer-encoding", "set-cookie", "connection"),
}


# The names are Playwright's. It looks for each browser in the same places.
_WINDOWS_PLACES = {
    "msedge": "Microsoft/Edge/Application/msedge.exe",
    "chrome": "Google/Chrome/Application/chrome.exe",
}
_MAC_PLACES = {
    "msedge": "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "chrome": "Google Chrome.app/Contents/MacOS/Google Chrome",
}
BROWSER_NAMES = {"msedge": "Microsoft Edge", "chrome": "Google Chrome"}


def installed_channel() -> str | None:
    """Edge comes with Windows. A Mac often has only Chrome, and some computers have neither."""
    if sys.platform == "win32":
        variables = ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)")
        roots = [Path(os.environ[name]) for name in variables if os.environ.get(name)]
        places = _WINDOWS_PLACES
    else:
        roots, places = [Path("/Applications")], _MAC_PLACES
    for channel, place in places.items():
        if any((root / place).is_file() for root in roots):
            return channel
    return None


def installed_browser() -> EdgeBrowser | None:
    """``None`` is fine. Pages that need JavaScript are then marked for a manual check."""
    channel = installed_channel()
    return EdgeBrowser(channel) if channel else None


class EdgeBrowser:
    def __init__(self, channel: str = "msedge") -> None:
        self.channel = channel

    async def render(self, url: str, fetch: BrowserFetch) -> tuple[int, str]:
        # Only the worker has Playwright, and most batches never need it.
        from playwright.async_api import Error, async_playwright

        used = {"files": 0, "bytes": 0}

        async def answer(route: Route) -> None:
            request = route.request
            used["files"] += 1
            if (
                request.resource_type in _SKIPPED
                or request.method not in {"GET", "POST", "OPTIONS"}
                or used["files"] > FILES_PER_PAGE
                or used["bytes"] > BYTES_PER_PAGE
            ):
                await route.abort()
                return
            headers = {k: v for k, v in request.headers.items() if k.lower() in _SENT}
            try:
                found = await fetch(request.method, request.url, headers, request.post_data_buffer)
            except FetchError:
                await route.abort()
                return
            used["bytes"] += len(found.content)
            await route.fulfill(
                status=found.status, headers=_kept(found.headers), body=found.content
            )

        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(
                    channel=self.channel, headless=True, proxy={"server": NO_PROXY_ANSWERS}
                )
                try:
                    context = await browser.new_context(
                        user_agent=USER_AGENT,
                        accept_downloads=False,
                        service_workers="block",
                        locale="en",
                    )
                    await context.route("**/*", answer)
                    page = await context.new_page()
                    response = await page.goto(url, wait_until="domcontentloaded")
                    await page.wait_for_timeout(SETTLE_MS)
                    return response.status if response else 200, await page.content()
                finally:
                    await browser.close()
        except Error as error:
            raise FetchError("network", "The browser could not open the page") from error


def _kept(headers: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in headers.items() if name.lower() not in _DROPPED}

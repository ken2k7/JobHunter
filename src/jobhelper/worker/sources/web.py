"""What the pipeline needs from the web. The safe implementation is in ``verify/fetch.py``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from jobhelper.worker.pipeline.text import html_to_text

FetchErrorCode = Literal[
    "not_allowed",  # robots.txt says no
    "blocked",  # 401, 403, 429, a CAPTCHA or a sign-in page
    "unsafe_address",  # not http(s), or a private network address
    "too_large",
    "timeout",
    "network",
    "server_error",
    "not_text",
]

# The site refused us. Never try to get around it; a person can look instead.
MANUAL_CHECK_CODES: frozenset[str] = frozenset({"not_allowed", "blocked"})


class FetchError(Exception):
    def __init__(self, code: FetchErrorCode, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code: FetchErrorCode = code


@dataclass(frozen=True)
class Page:
    """A page that answered. 404 and 410 are answers too, because they mean "closed"."""

    url: str
    final_url: str
    status: int
    text: str
    content_type: str = "text/html"

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError:
            raise FetchError("not_text", "expected JSON") from None


class WebFetcher(Protocol):
    async def get(self, url: str) -> Page: ...

    async def post_json(self, url: str, body: dict[str, Any]) -> Page: ...

    async def render(self, url: str) -> Page:
        """Open the page in a browser. Only used when ``get`` finds no useful text."""
        ...


USEFUL_TEXT = 200


async def open_page(web: WebFetcher, url: str) -> Page:
    """Fetch a page. Use the browser only when normal fetching finds no useful text."""
    page = await web.get(url)
    if (
        not page.ok
        or "html" not in page.content_type
        or len(html_to_text(page.text)) >= USEFUL_TEXT
    ):
        return page
    try:
        rendered = await web.render(page.final_url)
    except FetchError:
        return page
    return rendered if rendered.ok else page

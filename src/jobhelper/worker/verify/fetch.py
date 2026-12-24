"""Polite and safe page access: the only way the worker opens web pages (Section 11.3)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpcore
import httpx
from bs4.dammit import UnicodeDammit

from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import write_atomic
from jobhelper.worker.sources.web import FetchError, Page
from jobhelper.worker.verify.addresses import (
    Allowed,
    CheckedBackend,
    Resolver,
    checked_addresses,
    is_public,
    resolve,
    split_host,
)

USER_AGENT = "JobHelper/1.0 (personal job search)"
ROBOTS_NAME = "JobHelper"
HOST_GAP_SECONDS = 2.0
LONGEST_CRAWL_DELAY = 30.0
HOSTS_AT_ONCE = 8
BROWSER_PAGES_AT_ONCE = 2
TIMEOUT_SECONDS = 20.0
RETRIES = 2
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
CACHE_FOR = timedelta(hours=24)

_REDIRECTS = {301, 302, 303, 307, 308}
_REFUSED = {401, 403, 407, 429, 451, 999}  # LinkedIn answers 999.
_RETRY = {"network", "timeout", "server_error"}
_TEXT_TYPES = ("text/", "json", "xml", "javascript")


@dataclass(frozen=True)
class Answer:
    """One answer from a website, before it is turned into text."""

    status: int
    headers: Mapping[str, str]
    content: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    @property
    def charset(self) -> str | None:
        for part in self.headers.get("content-type", "").split(";")[1:]:
            name, _, value = part.partition("=")
            if name.strip().lower() == "charset":
                return value.strip().strip("\"'") or None
        return None


class Browser(Protocol):
    """Opens a page without using the network itself. ``fetch`` does that, safely."""

    async def render(self, url: str, fetch: BrowserFetch) -> tuple[int, str]: ...


BrowserFetch = Callable[[str, str, Mapping[str, str], bytes | None], Awaitable[Answer]]


@dataclass
class _Host:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    free_at: float = 0.0
    gap: float = HOST_GAP_SECONDS
    refused_until: float = 0.0


@dataclass
class _Robots:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    rules: RobotFileParser | None = None
    read_at: datetime | None = None


def _transport(resolver: Resolver, allowed: Allowed) -> httpx.AsyncBaseTransport:
    context = httpx.create_ssl_context(trust_env=False)
    transport = httpx.AsyncHTTPTransport(verify=context, trust_env=False)
    # httpx has no public option for this. A test proves that the check is in place.
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=context,
        max_connections=HOSTS_AT_ONCE * 2,
        keepalive_expiry=5.0,
        network_backend=CheckedBackend(resolver, allowed),
    )
    return transport


class SafeFetcher:
    def __init__(
        self,
        cache: Path,
        *,
        browser: Browser | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = resolve,
        allowed: Allowed = is_public,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._cache = cache
        self._browser = browser
        self._resolver = resolver
        self._allowed = allowed
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._transport = transport or _transport(resolver, allowed)
        self._client: httpx.AsyncClient | None = None
        self._hosts: defaultdict[str, _Host] = defaultdict(_Host)
        self._robots: defaultdict[str, _Robots] = defaultdict(_Robots)
        self._slots = asyncio.Semaphore(HOSTS_AT_ONCE)
        self._browser_slots = asyncio.Semaphore(BROWSER_PAGES_AT_ONCE)
        self._tidied_at: datetime | None = None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- What the pipeline uses -----------------------------------------------------------

    async def get(self, url: str) -> Page:
        return await self._cached("GET", url, None)

    async def post_json(self, url: str, body: dict[str, Any]) -> Page:
        return await self._cached("POST", url, json.dumps(body, sort_keys=True).encode())

    async def render(self, url: str) -> Page:
        """Open the page in Microsoft Edge, for pages that are empty without JavaScript."""
        if self._browser is None:
            raise FetchError("network", "No browser is available")
        saved = self._load("BROWSER", url, None)
        if saved:
            return saved
        host, port = split_host(url)
        await checked_addresses(host, port, self._resolver, self._allowed)
        await self._check_robots(url)
        async with self._browser_slots, self._turn(host):
            try:
                async with asyncio.timeout(TIMEOUT_SECONDS):
                    status, text = await self._browser.render(url, self._for_browser)
            except TimeoutError:
                raise FetchError("timeout") from None
        page = Page(url, url, status, text[:MAX_BYTES])
        self._save("BROWSER", None, page)
        return page

    # --- Requests -------------------------------------------------------------------------

    async def _cached(self, method: str, url: str, body: bytes | None) -> Page:
        url = urldefrag(url).url
        saved = self._load(method, url, body)
        if saved:
            return saved
        page = await self._follow(method, url, body)
        if page.ok or page.status in {404, 410}:
            self._save(method, body, page)
        return page

    async def _follow(
        self, method: str, url: str, body: bytes | None, *, for_robots: bool = False
    ) -> Page:
        """Every address on the way is checked, not only the first one."""
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            host, port = split_host(current)
            await checked_addresses(host, port, self._resolver, self._allowed)
            if not for_robots:
                await self._check_robots(current)
            answer = await self._with_retries(method, current, body)
            target = answer.headers.get("location")
            if answer.status in _REDIRECTS and target:
                if answer.status == 303 or (method == "POST" and answer.status in {301, 302}):
                    method, body = "GET", None
                current = urldefrag(urljoin(current, target)).url
                continue
            return self._to_page(url, current, answer, any_type=for_robots)
        raise FetchError("network", "The page redirects too many times")

    @staticmethod
    def _to_page(url: str, final_url: str, answer: Answer, *, any_type: bool) -> Page:
        kind = answer.content_type
        if answer.content and kind and not any_type and not any(t in kind for t in _TEXT_TYPES):
            raise FetchError("not_text", kind[:60])
        known = [answer.charset] if answer.charset else []
        text = UnicodeDammit(answer.content, known, is_html="html" in kind).unicode_markup or ""
        return Page(url, final_url, answer.status, text, kind or "text/html")

    async def _with_retries(self, method: str, url: str, body: bytes | None) -> Answer:
        host, _ = split_host(url)
        headers = {"content-type": "application/json"} if body is not None else {}
        for attempt in range(RETRIES + 1):
            if self._hosts[host].refused_until > self._monotonic():
                raise FetchError("blocked", "The website asked us to stop")
            try:
                async with self._turn(host):
                    answer = await self._once(method, url, headers, body)
                self._check_status(host, answer)
            except FetchError as error:
                if error.code not in _RETRY or attempt == RETRIES:
                    log_event("page_failed", host=host, code=error.code)
                    raise
                await self._sleep(HOST_GAP_SECONDS * (attempt + 1))
            else:
                return answer
        raise AssertionError("unreachable")

    def _check_status(self, host: str, answer: Answer) -> None:
        if answer.status == 429:
            # Leave the whole website alone for a while instead of asking for the next page.
            self._hosts[host].refused_until = self._monotonic() + 30 * 60
        challenge = answer.headers.get("cf-mitigated") == "challenge"
        if answer.status in _REFUSED or challenge:
            raise FetchError("blocked", str(answer.status))
        if answer.status >= 500:
            raise FetchError("server_error", str(answer.status))

    @asynccontextmanager
    async def _turn(self, host: str) -> AsyncIterator[None]:
        """One request at a time for each host, with a gap. Eight hosts at most."""
        state = self._hosts[host]
        async with state.lock:
            wait = state.free_at - self._monotonic()
            if wait > 0:
                await self._sleep(wait)
            async with self._slots:
                try:
                    yield
                finally:
                    state.free_at = self._monotonic() + state.gap

    async def _once(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> Answer:
        if self._client is None:
            self._client = httpx.AsyncClient(
                transport=self._transport,
                headers={
                    "user-agent": USER_AGENT,
                    "accept": "text/html,application/xhtml+xml,application/json,*/*;q=0.5",
                    "accept-language": "en",
                },
                timeout=TIMEOUT_SECONDS,
                follow_redirects=False,
                trust_env=False,
                # Never keep a session with a website.
                cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
            )
        try:
            async with (
                asyncio.timeout(TIMEOUT_SECONDS),
                self._client.stream(method, url, headers=dict(headers), content=body) as response,
            ):
                return await self._read(response)
        except (TimeoutError, httpx.TimeoutException):
            raise FetchError("timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as error:
            raise FetchError("network", type(error).__name__) from None

    @staticmethod
    async def _read(response: httpx.Response) -> Answer:
        headers = {name.lower(): value for name, value in response.headers.items()}
        if response.status_code in _REDIRECTS:
            return Answer(response.status_code, headers, b"")
        size = headers.get("content-length", "")
        if size.isdigit() and int(size) > MAX_BYTES:
            raise FetchError("too_large")
        content = bytearray()
        async for chunk in response.aiter_bytes(64 * 1024):
            content += chunk
            if len(content) > MAX_BYTES:
                raise FetchError("too_large")
        return Answer(response.status_code, headers, bytes(content))

    async def _for_browser(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> Answer:
        """Files that a page needs. They belong to one page view, so there is no gap."""
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            host, port = split_host(current)
            await checked_addresses(host, port, self._resolver, self._allowed)
            answer = await self._once(method, current, headers, body)
            target = answer.headers.get("location")
            if answer.status not in _REDIRECTS or not target:
                return answer
            current = urldefrag(urljoin(current, target)).url
        raise FetchError("network", "The page redirects too many times")

    # --- robots.txt -----------------------------------------------------------------------

    async def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        saved = self._robots[origin]
        async with saved.lock:
            now = self._clock()
            if saved.rules is None or saved.read_at is None or now - saved.read_at > CACHE_FOR:
                saved.rules = await self._read_robots(origin)
                saved.read_at = now
                delay = saved.rules.crawl_delay(ROBOTS_NAME)
                gap = min(float(delay or 0), LONGEST_CRAWL_DELAY)
                self._hosts[split_host(url)[0]].gap = max(HOST_GAP_SECONDS, gap)
        if not saved.rules.can_fetch(ROBOTS_NAME, url):
            raise FetchError("not_allowed", "robots.txt")

    async def _read_robots(self, origin: str) -> RobotFileParser:
        """RFC 9309: a missing file allows everything, a broken server allows nothing."""
        rules = RobotFileParser()
        try:
            page = await self._follow("GET", f"{origin}/robots.txt", None, for_robots=True)
        except FetchError as error:
            if error.code in {"network", "timeout", "unsafe_address"}:
                raise  # The website itself cannot be reached.
            rules.parse(["User-agent: *", "Disallow: /"])
        else:
            rules.parse(page.text.splitlines() if page.ok else [])
        return rules

    # --- Cache ----------------------------------------------------------------------------

    def _path(self, method: str, url: str, body: bytes | None) -> Path:
        key = f"{method} {url}\n".encode("utf-8", "surrogatepass") + (body or b"")
        return self._cache / f"{hashlib.sha256(key).hexdigest()}.json"

    def _load(self, method: str, url: str, body: bytes | None) -> Page | None:
        try:
            saved = json.loads(self._path(method, url, body).read_bytes())
            if self._clock() - datetime.fromisoformat(saved["at"]) < CACHE_FOR:
                return Page(**saved["page"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _save(self, method: str, body: bytes | None, page: Page) -> None:
        now = self._clock()
        data = json.dumps({"at": now.isoformat(), "page": asdict(page)}, ensure_ascii=False)
        try:
            self._cache.mkdir(parents=True, exist_ok=True)
            path = self._path(method, page.url, body)
            write_atomic(path, data.encode("utf-8", "surrogatepass"))
        except OSError as error:
            log_event("page_cache_failed", error=error)
        if self._tidied_at is None or now - self._tidied_at > timedelta(hours=1):
            self._tidied_at = now
            self._tidy(now)

    def _tidy(self, now: datetime) -> None:
        """Delete pages older than 24 hours."""
        for path in self._cache.glob("*.json"):
            with suppress(OSError):
                if now.timestamp() - path.stat().st_mtime > CACHE_FOR.total_seconds():
                    path.unlink()

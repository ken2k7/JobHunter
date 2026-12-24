"""Safe and polite page access (SPEC.md Section 11.3). Nothing here leaves this computer."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator, Mapping
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer
from typing import Any

import httpx
import pytest

from jobhelper.worker.sources.web import FetchError, open_page
from jobhelper.worker.verify.addresses import is_public
from jobhelper.worker.verify.browser import EdgeBrowser
from jobhelper.worker.verify.fetch import MAX_BYTES, USER_AGENT, BrowserFetch, SafeFetcher
from tests.integration.pipeline_tools import FakeTime

PUBLIC = "93.184.215.14"
Handler = Callable[[httpx.Request], httpx.Response]


async def everything_is_public(host: str, port: int) -> list[str]:
    return [PUBLIC]


class Site:
    """Answers from a table of paths and remembers when each request arrived."""

    def __init__(self, pages: dict[str, Any], robots: Any = 404) -> None:
        self.pages = {"/robots.txt": robots, **pages}
        self.time = FakeTime()
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []
        self.active = self.most = 0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.times.append(self.time.monotonic())
        self.active += 1
        self.most = max(self.most, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        full = str(request.url)
        answer = self.pages.get(full, self.pages.get(request.url.path, 404))
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, html="<p>status page</p>")
        if isinstance(answer, str):
            return httpx.Response(200, html=answer)
        assert isinstance(answer, httpx.Response)
        return answer

    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests if r.url.path != "/robots.txt"]

    def fetcher(self, cache: Path, **options: Any) -> SafeFetcher:
        return SafeFetcher(
            cache,
            transport=httpx.MockTransport(self.handle),
            clock=self.time,
            monotonic=self.time.monotonic,
            sleep=self.time.sleep,
            **{"resolver": everything_is_public, **options},
        )


def moved(target: str, status: int = 302) -> httpx.Response:
    return httpx.Response(status, headers={"location": target})


async def error_code(work: Any) -> str:
    with pytest.raises(FetchError) as caught:
        await work
    return caught.value.code


# --- Addresses ---


@pytest.mark.parametrize(
    "address",
    [
        *(
            "127.0.0.1",
            "127.8.9.1",
            "0.0.0.0",  # noqa: S104
            "10.1.2.3",
            "172.16.0.1",
            "172.31.255.255",
        ),
        *("192.168.1.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "255.255.255.255"),
        *("192.0.2.1", "240.0.0.1", "::1", "::", "fe80::1", "fe80::1%en0", "fc00::1", "fd12::1"),
        *("ff02::1", "::ffff:127.0.0.1", "::ffff:192.168.1.1", "64:ff9b::7f00:1", "2002:7f00:1::"),
        *("64:ff9b::a9fe:a9fe", "2001:db8::1", "not an address", ""),
    ],
)
def test_private_addresses_are_refused(address: str) -> None:
    assert not is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public(address)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/a",
        "javascript:alert(1)",
        "data:text/html,hi",
        "https:///no-host",
        "https://user:secret@example.com/",
        "https://example.com:99999/",
        "//example.com/",
        "",
    ],
)
async def test_other_kinds_of_address_are_refused(tmp_path: Path, url: str) -> None:
    site = Site({})
    assert await error_code(site.fetcher(tmp_path).get(url)) == "unsafe_address"
    assert site.requests == []


@pytest.mark.parametrize("method", ["get", "post_json", "render"])
async def test_a_name_with_a_private_address_is_refused(tmp_path: Path, method: str) -> None:
    async def resolver(host: str, port: int) -> list[str]:
        return [PUBLIC, "192.168.1.1"]  # One private address is enough.

    site = Site({"/": "hello"})
    fetcher = site.fetcher(tmp_path, resolver=resolver, browser=FakeBrowser())
    arguments: tuple[Any, ...] = ({},) if method == "post_json" else ()
    work = getattr(fetcher, method)("https://inside.example.com/", *arguments)
    assert await error_code(work) == "unsafe_address"
    assert site.requests == []


@pytest.mark.parametrize(
    "target",
    ["http://127.0.0.1/admin", "http://[::1]/", "http://router.example.com/", "file:///etc/passwd"],
)
async def test_a_redirect_to_a_private_address_is_refused(tmp_path: Path, target: str) -> None:
    async def resolver(host: str, port: int) -> list[str]:
        return {"127.0.0.1": ["127.0.0.1"], "::1": ["::1"], "router.example.com": ["10.0.0.1"]}.get(
            host, [PUBLIC]
        )

    site = Site({"/start": moved("/next"), "/next": moved(target)})
    fetcher = site.fetcher(tmp_path, resolver=resolver)
    assert await error_code(fetcher.get("https://example.com/start")) == "unsafe_address"
    assert site.paths() == ["/start", "/next"]


@pytest.fixture
def local_site() -> Iterator[tuple[int, list[str]]]:
    """A real web server on this computer, to test real connections."""
    seen: list[str] = []

    class Answers(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(f"{self.headers['host']}{self.path}")
            body = b"<h1>Hello</h1>" if self.path != "/robots.txt" else b""
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(body)))
            self.send_header("set-cookie", "session=1")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            pass

    # HTTPServer looks up this computer's name when it starts, which is slow and uses DNS.
    server = TCPServer(("127.0.0.1", 0), Answers)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()
    yield server.server_address[1], seen
    server.shutdown()
    thread.join()
    server.server_close()


async def test_a_real_connection_uses_the_checked_address(
    tmp_path: Path, local_site: tuple[int, list[str]]
) -> None:
    port, seen = local_site
    asked: list[str] = []

    async def resolver(host: str, port: int) -> list[str]:
        asked.append(host)
        return ["127.0.0.1"]

    time = FakeTime()
    fetcher = SafeFetcher(
        tmp_path, resolver=resolver, allowed=lambda address: True, sleep=time.sleep
    )
    page = await fetcher.get(f"http://made-up.example.com:{port}/a")
    await fetcher.close()
    assert page.text == "<h1>Hello</h1>"
    assert seen == [f"made-up.example.com:{port}/robots.txt", f"made-up.example.com:{port}/a"]
    assert set(asked) == {"made-up.example.com"}


async def test_a_name_that_changes_to_a_private_address_is_refused(
    tmp_path: Path, local_site: tuple[int, list[str]]
) -> None:
    port, seen = local_site
    answers = [[PUBLIC], ["127.0.0.1"]]

    async def resolver(host: str, port: int) -> list[str]:
        return answers.pop(0) if len(answers) > 1 else answers[0]

    fetcher = SafeFetcher(tmp_path, resolver=resolver)
    assert await error_code(fetcher.get(f"http://rebind.example.com:{port}/")) == "unsafe_address"
    await fetcher.close()
    assert seen == []


# --- Good manners ---


async def test_requests_are_honest_and_two_seconds_apart(tmp_path: Path) -> None:
    site = Site({"/a": "A", "/b": "B", "/c": "C"})
    fetcher = site.fetcher(tmp_path)
    await asyncio.gather(*(fetcher.get(f"https://example.com/{name}") for name in "abc"))
    gaps = [b - a for a, b in zip(site.times, site.times[1:], strict=False)]
    assert len(site.times) == 4  # robots.txt once, then three pages.
    assert all(gap >= 2 for gap in gaps)
    assert site.most == 1
    assert {r.headers["user-agent"] for r in site.requests} == {USER_AGENT}
    assert not any("cookie" in r.headers for r in site.requests)


async def test_at_most_eight_websites_at_once(tmp_path: Path) -> None:
    site = Site({"/a": "A"})
    fetcher = site.fetcher(tmp_path)
    await asyncio.gather(*(fetcher.get(f"https://site{n}.example.com/a") for n in range(20)))
    assert site.most == 8


ROBOTS = "User-agent: *\nDisallow: /private\nDisallow: /*?print=\nCrawl-delay: 7\n"


async def test_robots_rules_are_followed(tmp_path: Path) -> None:
    pages = {"/private/1": "x", "/open": "A", "/open2": "B", "/go": moved("/private/1")}
    site = Site(pages, robots=ROBOTS)
    fetcher = site.fetcher(tmp_path)
    for path in ("private/1", "open?print=1", "go"):
        assert await error_code(fetcher.get(f"https://example.com/{path}")) == "not_allowed"
    assert site.paths() == ["/go"]
    await fetcher.get("https://example.com/open")
    await fetcher.get("https://example.com/open2")
    assert site.times[-1] - site.times[-2] >= 7


@pytest.mark.parametrize(
    ("robots", "allowed"),
    [
        (404, True),
        ("", True),
        ("User-agent: JobHelper\nDisallow: /\n\nUser-agent: *\nAllow: /", False),
        ("User-agent: OtherBot\nDisallow: /", True),
        (403, False),
        (503, False),
    ],
)
async def test_missing_and_broken_robots_files(tmp_path: Path, robots: Any, allowed: bool) -> None:
    fetcher = Site({"/a": "A"}, robots=robots).fetcher(tmp_path)
    if allowed:
        assert (await fetcher.get("https://example.com/a")).text == "A"
    else:
        assert await error_code(fetcher.get("https://example.com/a")) == "not_allowed"


# --- Errors ---


@pytest.mark.parametrize(
    ("problem", "code"),
    [
        (httpx.ConnectError("no"), "network"),
        (httpx.ReadTimeout("slow"), "timeout"),
        (500, "server_error"),
        (503, "server_error"),
    ],
)
async def test_temporary_problems_are_tried_three_times(
    tmp_path: Path, problem: Any, code: str
) -> None:
    site = Site({"/a": [problem] * 3})
    assert await error_code(site.fetcher(tmp_path).get("https://example.com/a")) == code
    assert len(site.paths()) == 3
    site = Site({"/a": [problem, problem, "A"]})
    assert (await site.fetcher(tmp_path / "2").get("https://example.com/a")).text == "A"


@pytest.mark.parametrize("status", [401, 403, 429, 999])
async def test_a_refusal_is_final(tmp_path: Path, status: int) -> None:
    site = Site({"/a": status})
    assert await error_code(site.fetcher(tmp_path).get("https://example.com/a")) == "blocked"
    assert site.paths() == ["/a"]


async def test_too_many_requests_stops_the_whole_website(tmp_path: Path) -> None:
    site = Site({"/a": 429, "/b": "B"})
    fetcher = site.fetcher(tmp_path)
    assert await error_code(fetcher.get("https://example.com/a")) == "blocked"
    assert await error_code(fetcher.get("https://example.com/b")) == "blocked"
    assert site.paths() == ["/a"]


@pytest.mark.parametrize("status", [404, 410])
async def test_missing_pages_are_answers(tmp_path: Path, status: int) -> None:
    page = await Site({"/a": status}).fetcher(tmp_path).get("https://example.com/a")
    assert (page.status, page.ok) == (status, False)


async def test_large_pages_stop_early(tmp_path: Path) -> None:
    big = "x" * (MAX_BYTES + 1)
    honest = httpx.Response(200, headers={"content-type": "text/html"}, content=big)

    async def pieces() -> Any:
        for _ in range(1000):
            yield b"x" * 100_000

    endless = httpx.Response(200, headers={"content-type": "text/html"}, content=pieces())
    for answer in (honest, endless):
        fetcher = Site({"/a": answer}).fetcher(tmp_path)
        assert await error_code(fetcher.get("https://example.com/a")) == "too_large"


async def test_files_that_are_not_text_are_refused(tmp_path: Path) -> None:
    pdf = httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")
    fetcher = Site({"/a": pdf}).fetcher(tmp_path)
    assert await error_code(fetcher.get("https://example.com/a")) == "not_text"


async def test_endless_redirects_stop(tmp_path: Path) -> None:
    site = Site({"/a": [moved("/a") for _ in range(50)]})
    assert await error_code(site.fetcher(tmp_path).get("https://example.com/a")) == "network"
    assert len(site.paths()) == 6


async def test_old_arabic_pages_are_readable(tmp_path: Path) -> None:
    content = '<meta charset="windows-1256"><p>مشرف عمليات</p>'.encode("windows-1256")
    answer = httpx.Response(200, headers={"content-type": "text/html"}, content=content)
    page = await Site({"/a": answer}).fetcher(tmp_path).get("https://example.com/a")
    assert "مشرف عمليات" in page.text


async def test_redirects_report_the_last_address(tmp_path: Path) -> None:
    site = Site({"/a": moved("https://other.example.com/b#top", 301), "/b": "B"})
    page = await site.fetcher(tmp_path).get("https://example.com/a")
    assert (page.url, page.final_url) == ("https://example.com/a", "https://other.example.com/b")


# --- Cache ---


async def test_pages_are_kept_for_24_hours(tmp_path: Path) -> None:
    site = Site({"/a": "A", "/search": "[]"})
    for _ in range(2):
        fetcher = site.fetcher(tmp_path)
        assert (await fetcher.get("https://example.com/a#part")).text == "A"
        await fetcher.post_json("https://example.com/search", {"text": "one"})
    assert site.paths() == ["/a", "/search"]
    await fetcher.post_json("https://example.com/search", {"text": "two"})
    assert site.paths() == ["/a", "/search", "/search"]
    site.time.now = site.time.now.replace(day=site.time.now.day + 1, hour=23)
    await site.fetcher(tmp_path).get("https://example.com/a")
    assert site.paths()[-1] == "/a"


async def test_failures_are_not_kept(tmp_path: Path) -> None:
    site = Site({"/a": [500, 500, 500, "A"]})
    fetcher = site.fetcher(tmp_path)
    assert await error_code(fetcher.get("https://example.com/a")) == "server_error"
    assert (await fetcher.get("https://example.com/a")).text == "A"


async def test_a_damaged_cache_is_ignored(tmp_path: Path) -> None:
    site = Site({"/a": "A"})
    await site.fetcher(tmp_path).get("https://example.com/a")
    for path in tmp_path.glob("*.json"):
        path.write_text("{broken")
    assert (await site.fetcher(tmp_path).get("https://example.com/a")).text == "A"


# --- Browser ---


class FakeBrowser:
    """Asks for the page and one more file, the way a real page does."""

    def __init__(self, wanted: str = "https://api.example.com/jobs") -> None:
        self.wanted = wanted
        self.problem: str | None = None
        self.active = self.most = 0

    async def render(self, url: str, fetch: BrowserFetch) -> tuple[int, str]:
        self.active += 1
        self.most = max(self.most, self.active)
        headers: Mapping[str, str] = {}
        answer = await fetch("GET", url, headers, None)
        try:
            await fetch("GET", self.wanted, headers, None)
        except FetchError as error:
            self.problem = error.code
        await asyncio.sleep(0.01)
        self.active -= 1
        return answer.status, "<main>" + "Rendered text. " * 30 + "</main>"


async def test_the_browser_is_used_only_when_a_page_has_no_text(tmp_path: Path) -> None:
    site = Site({"/full": "<p>" + "Useful text. " * 30 + "</p>", "/empty": "<div id=app></div>"})
    fetcher = site.fetcher(tmp_path, browser=FakeBrowser())
    assert "Useful" in (await open_page(fetcher, "https://example.com/full")).text
    assert "Rendered" in (await open_page(fetcher, "https://example.com/empty")).text


async def test_a_missing_browser_leaves_the_empty_page(tmp_path: Path) -> None:
    fetcher = Site({"/empty": "<div id=app></div>"}).fetcher(tmp_path)
    assert (await open_page(fetcher, "https://example.com/empty")).text == "<div id=app></div>"


async def test_scripts_in_a_page_cannot_reach_private_addresses(tmp_path: Path) -> None:
    async def resolver(host: str, port: int) -> list[str]:
        return ["192.168.1.1"] if host == "router.example.com" else [PUBLIC]

    browser = FakeBrowser("http://router.example.com/admin")
    site = Site({"/a": "x", "/admin": "secret"})
    await site.fetcher(tmp_path, resolver=resolver, browser=browser).render("https://e.com/a")
    assert browser.problem == "unsafe_address"
    assert "/admin" not in site.paths()


async def test_the_browser_follows_robots_and_opens_two_pages_at_most(tmp_path: Path) -> None:
    browser = FakeBrowser()
    site = Site({"/a": "x", "/private": "x"}, robots="User-agent: *\nDisallow: /private")
    fetcher = site.fetcher(tmp_path, browser=browser)
    assert await error_code(fetcher.render("https://example.com/private")) == "not_allowed"
    await asyncio.gather(*(fetcher.render(f"https://s{n}.example.com/a") for n in range(6)))
    assert browser.most == 2


SCRIPT_PAGE = """<!doctype html><html><body><div id="app"></div><img src="/logo.png"><script>
const show = (id, text) => {
  const line = document.createElement("p");
  line.id = id; line.textContent = text; document.body.append(line);
};
fetch("/api/jobs").then(r => r.json()).then(d => show("job", d.title));
fetch("http://router.example.com/admin").then(r => r.text())
  .then(t => show("leak", t)).catch(() => show("private", "refused"));
fetch("/away").then(r => r.text()).then(t => show("leak", t)).catch(() => show("away", "refused"));
</script></body></html>"""


async def test_a_real_browser_runs_scripts_without_its_own_network(tmp_path: Path) -> None:
    """Uses Edge, or Chrome when Edge is missing. Every answer comes from the table below."""

    async def resolver(host: str, port: int) -> list[str]:
        return ["192.168.1.1"] if host == "router.example.com" else [PUBLIC]

    site = Site(
        {
            "/a": SCRIPT_PAGE,
            "/api/jobs": httpx.Response(200, json={"title": "Operations Supervisor"}),
            "/away": moved("http://router.example.com/admin"),
            "/admin": "secret",
        }
    )
    for channel in ("msedge", "chrome"):
        fetcher = site.fetcher(tmp_path, resolver=resolver, browser=EdgeBrowser(channel))
        try:
            page = await fetcher.render("https://example.com/a")
        except FetchError:
            continue
        assert '<p id="job">Operations Supervisor</p>' in page.text
        assert '<p id="private">refused</p>' in page.text
        assert '<p id="away">refused</p>' in page.text
        assert "secret" not in page.text
        assert "/admin" not in site.paths()
        assert "/logo.png" not in site.paths()
        return
    pytest.skip("Neither Edge nor Chrome is installed")

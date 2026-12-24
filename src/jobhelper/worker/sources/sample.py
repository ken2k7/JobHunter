"""Offline stand-ins for job boards and web pages, used with the mock engine."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from datetime import date, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jobhelper.shared.models import CandidateJob, utc_now
from jobhelper.shared.paths import resource_folder
from jobhelper.worker.pipeline.text import fold
from jobhelper.worker.pipeline.urls import clean_url
from jobhelper.worker.sources.boards import BoardPage, BoardQuery
from jobhelper.worker.sources.web import FetchError, Page

_DATE_TOKEN = re.compile(r"\{\{date:(-?\d+)\}\}")


def fill_dates(text: str, today: date) -> str:
    """Turn ``{{date:-4}}`` into the date four days ago."""
    return _DATE_TOKEN.sub(lambda match: (today + timedelta(days=int(match[1]))).isoformat(), text)


class SampleData:
    """The fictional postings, with dates that follow today's date."""

    def __init__(
        self,
        folder: Path | None = None,
        today: Callable[[], date] = lambda: utc_now().date(),
    ) -> None:
        self.folder = folder or resource_folder("fixtures")
        self.today = today

    @cached_property
    def postings(self) -> list[dict[str, Any]]:
        text = (self.folder / "postings" / "index.json").read_text(encoding="utf-8")
        loaded: list[dict[str, Any]] = json.loads(fill_dates(text, self.today()))
        return loaded

    @cached_property
    def employers(self) -> list[dict[str, Any]]:
        path = self.folder / "sample_person" / "employers.json"
        loaded: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
        return loaded

    @cached_property
    def company_pages(self) -> set[str]:
        """The pages that the sample company notes name as their sources."""
        path = self.folder / "engine" / "company_brief.json"
        saved = json.loads(path.read_text(encoding="utf-8"))["saved"]
        return {source["url"] for item in saved for source in item["answer"]["sources"]}

    def page(self, name: str) -> str:
        path = self.folder / "postings" / name
        return fill_dates(path.read_text(encoding="utf-8"), self.today())


class SampleWeb:
    """The fictional websites. Any other address does not exist."""

    def __init__(self, data: SampleData) -> None:
        self.data = data
        self.opened: list[str] = []

    async def get(self, url: str) -> Page:
        self.opened.append(url)
        host = urlsplit(url).hostname or ""
        if host == "closed-doors.example.com":
            raise FetchError("blocked", "Sample website that refuses automatic checks")
        for posting in self.data.postings:
            if clean_url(posting["url"]) == clean_url(url):
                text = self.data.page(posting["page"])
                return Page(url, posting["redirect_to"] or url, posting["status"], text)
        for employer in self.data.employers:
            if employer["careers_url"] == url:
                return Page(url, url, 200, self._careers_page(employer["name"], host))
        if url in self.data.company_pages:
            return Page(url, url, 200, "<h1>About this made-up company</h1>")
        if any(urlsplit(posting["url"]).hostname == host for posting in self.data.postings):
            return Page(url, url, 404, "<h1>Page not found</h1>")
        raise FetchError("network", "There is no such sample website")

    async def post_json(self, url: str, body: dict[str, Any]) -> Page:
        return await self.get(url)

    async def render(self, url: str) -> Page:
        return await self.get(url)

    def _careers_page(self, name: str, host: str) -> str:
        openings = [
            f'<li><a href="{html.escape(p["url"])}">{html.escape(p["title"])}</a></li>'
            for p in self.data.postings
            if p["source"] == "company_site" and urlsplit(p["url"]).hostname == host
        ]
        about = f"{html.escape(name)} is a made-up company, used only to test Job Helper. " * 4
        return f"<main><h1>Careers</h1><p>{about}</p><ul>{''.join(openings)}</ul></main>"


class SampleBoards:
    """Returns each board's postings on its first search, then only matching titles."""

    def __init__(self, data: SampleData) -> None:
        self.data = data
        self._searched: set[str] = set()

    async def search(self, board: str, query: BoardQuery) -> BoardPage:
        first = board not in self._searched
        self._searched.add(board)
        words = set(fold(query.title).split())
        jobs = [
            self._candidate(posting)
            for posting in self.data.postings
            if posting["source"] == board
            and (first or words <= set(fold(posting["title"]).split()))
        ]
        return BoardPage("ok" if jobs else "empty", jobs)

    @staticmethod
    def _candidate(posting: dict[str, Any]) -> CandidateJob:
        return CandidateJob(
            candidate_id=f"{posting['source']}-{posting['id']}",
            source=posting["source"],
            source_url=posting["url"],
            canonical_url=posting["url"],
            company=posting["company"],
            title=posting["title"],
            location=f"{posting['city']}, {posting['country']}",
            posted_on=posting["posted_on"],
            closes_on=None,  # Boards rarely say when a job closes. The page itself does.
            salary_text=posting["salary"],
            employment_type=posting["employment_type"],
            description_text=posting["description_text"],
        )

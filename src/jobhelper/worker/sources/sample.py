"""Offline stand-ins for job boards and web pages, used with the mock engine."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

from jobhelper.shared.models import CandidateJob, utc_now
from jobhelper.shared.paths import resource_folder
from jobhelper.worker.pipeline.text import fold
from jobhelper.worker.sources.boards import BoardPage, BoardQuery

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

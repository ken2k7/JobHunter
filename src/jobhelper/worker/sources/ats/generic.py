"""Any other careers page: structured data, then the sitemap, then links that look like jobs."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.sources.ats.base import (
    AdapterError,
    AdapterMatch,
    FoundJob,
    JobQuery,
    choose,
    title_score,
    to_candidates,
)
from jobhelper.worker.sources.generic_page import (
    PostingDetails,
    details_from_structured,
    job_postings,
    links,
    read_posting,
)
from jobhelper.worker.sources.web import FetchError, Page, WebFetcher, open_page

PAGES_PER_EMPLOYER = 12
_JOB_PATH = re.compile(
    r"/(?:[a-z-]*(?:job|career|vacanc|opening|position|opportunit)[a-z-]*)/[^/]+", re.IGNORECASE
)
_NOT_A_JOB = re.compile(
    r"\.(?:pdf|docx?|jpe?g|png|zip)$|/(?:login|sign-?in|register|alerts?|faq|search|privacy)\b",
    re.IGNORECASE,
)


class GenericCareersPage:
    name = "generic"

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        return AdapterMatch(self.name, {"url": url})

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        url = config.get("url", "")
        page = await open_page(self.web, url)
        if not page.ok:
            raise AdapterError(f"The careers page answered {page.status}")
        found = [
            self._job(details_from_structured(data), str(data.get("url") or page.final_url))
            for data in job_postings(page.text, page.final_url)
        ]
        if len(found) < 2:
            found = await self._follow_links(page, query)
        return to_candidates(choose(found, query), query, listed=False)

    @staticmethod
    def _job(details: PostingDetails, url: str) -> FoundJob:
        return FoundJob(
            title=details.title or "",
            url=url,
            apply_url=details.apply_url,
            location=details.location,
            job_id=details.employer_job_id,
            posted_on=details.posted_on,
            closes_on=details.closes_on,
            employment_type=details.employment_type,
            salary_text=details.salary_text,
            description=details.description_text,
            company=details.company,
        )

    async def _follow_links(self, page: Page, query: JobQuery) -> list[FoundJob]:
        possible = {
            u: label for u, label in links(page.text, page.final_url) if self._is_job(page, u)
        }
        if len(possible) < 3:
            for address in await self._sitemap(page.final_url):
                if self._is_job(page, address):
                    possible.setdefault(address, address.rstrip("/").rsplit("/", 1)[-1])
        ranked = sorted(possible.items(), key=lambda item: -title_score(item[1], query.titles))
        jobs = []
        for address, label in ranked[:PAGES_PER_EMPLOYER]:
            try:
                answer = await self.web.get(address)
            except FetchError:
                continue  # One bad page must not hide the others.
            if answer.ok:
                details = read_posting(answer.text, answer.final_url)
                details.title = details.title or label
                if not details.says_closed:
                    jobs.append(self._job(details, address))
        return jobs

    @staticmethod
    def _is_job(page: Page, address: str) -> bool:
        """A page below the careers page, on the same website."""
        here, there = urlsplit(page.final_url), urlsplit(address)
        return (
            there.hostname == here.hostname
            and there.path.rstrip("/") != here.path.rstrip("/")
            and bool(_JOB_PATH.search(there.path))
            and not _NOT_A_JOB.search(there.path)
        )

    async def _sitemap(self, url: str) -> list[str]:
        try:
            page = await self.web.get(urljoin(url, "/sitemap.xml"))
        except FetchError:
            return []
        if not page.ok:
            return []
        tags = BeautifulSoup(page.text, "xml")("loc")
        return [str(tag.get_text(strip=True)) for tag in tags][:2000]

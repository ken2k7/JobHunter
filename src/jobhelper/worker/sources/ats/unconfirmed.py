"""Career systems without public documentation. All are OFF by default.

The addresses and field names below come from memory. Check each one against a real public
page during live testing before switching it on, and record the result in docs/decisions.md.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup

from jobhelper.shared.models import CandidateJob, utc_now
from jobhelper.worker.pipeline.text import html_to_text
from jobhelper.worker.sources.ats.base import (
    AdapterError,
    AdapterMatch,
    FoundJob,
    JobQuery,
    choose,
    title_score,
    to_candidates,
    token,
)
from jobhelper.worker.sources.ats.public_apis import read_json, rows, text
from jobhelper.worker.sources.generic_page import employment_type, parse_date, read_posting
from jobhelper.worker.sources.web import FetchError, WebFetcher

SEARCHES = 3


def _host(config: dict[str, str], ending: str) -> str:
    host = token(config, "host").lower()
    if not host.endswith(ending):
        raise AdapterError("The host setting is not valid")
    return host


class Workday:
    name = "workday"

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        pattern = (
            r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[\w-]+/)?"
            r"(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)"
        )
        match = re.search(pattern, f"{url} {html}")
        if not match:
            return None
        host = f"{match[1]}.{match[2]}.myworkdayjobs.com"
        return AdapterMatch(self.name, {"host": host, "tenant": match[1], "site": match[3]})

    @staticmethod
    def _posted(value: Any) -> date | None:
        """Workday shows "Posted 3 Days Ago". "30+ Days Ago" stays unknown."""
        shown = str(value or "").lower()
        today = utc_now().date()
        if "today" in shown:
            return today
        if "yesterday" in shown:
            return today - timedelta(days=1)
        match = re.search(r"\b(\d{1,2}) days? ago", shown)
        return today - timedelta(days=int(match[1])) if match else None

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        host = _host(config, ".myworkdayjobs.com")
        site = token(config, "site")
        api = f"https://{host}/wday/cxs/{token(config, 'tenant')}/{site}"
        listed: dict[str, FoundJob] = {}
        for title in query.titles[:SEARCHES]:
            body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": title}
            data = read_json(await self.web.post_json(f"{api}/jobs", body))
            for row in rows(data, "jobPostings"):
                path = text(row.get("externalPath")) or ""
                if re.match(r"^/job/[^?#\s]+$", path) and ".." not in path:
                    listed[path] = FoundJob(
                        title=text(row.get("title")) or "",
                        url=f"https://{host}/{site}{path}",
                        location=text(row.get("locationsText")),
                        posted_on=self._posted(row.get("postedOn")),
                        extra={"path": path},
                    )
        chosen = choose(listed.values(), query)
        for job in chosen:
            data = read_json(await self.web.get(f"{api}{job.extra['path']}"))
            info = data.get("jobPostingInfo") if isinstance(data, dict) else None
            if isinstance(info, dict):
                job.description = html_to_text(str(info.get("jobDescription") or ""))
                job.employment_type = employment_type(info.get("timeType"))
                job.job_id = text(info.get("jobReqId"))
                job.location = text(info.get("location")) or job.location
        return to_candidates(chosen, query)


class OracleRecruiting:
    name = "oracle"

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        pattern = (
            r"https://([\w.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[\w-]+/sites/([\w-]+)"
        )
        match = re.search(pattern, f"{url} {html}")
        return AdapterMatch(self.name, {"host": match[1], "site": match[2]}) if match else None

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        host, site = _host(config, ".oraclecloud.com"), token(config, "site")
        listed: dict[str, FoundJob] = {}
        for title in query.titles[:SEARCHES]:
            keyword = quote(re.sub(r"[^\w\s-]", " ", title))
            address = (
                f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                "?onlyData=true&expand=requisitionList.secondaryLocations"
                f"&finder=findReqs;siteNumber={site},keyword={keyword},limit=25"
            )
            for item in rows(read_json(await self.web.get(address)), "items"):
                for row in rows(item, "requisitionList"):
                    identifier = text(row.get("Id")) or ""
                    if not re.match(r"^[\w-]+$", identifier):
                        continue
                    page = (
                        f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{identifier}"
                    )
                    listed[identifier] = FoundJob(
                        title=text(row.get("Title")) or "",
                        url=page,
                        location=text(row.get("PrimaryLocation")),
                        job_id=identifier,
                        posted_on=parse_date(row.get("PostedDate")),
                        description=html_to_text(str(row.get("ShortDescriptionStr") or "")),
                    )
        return to_candidates(choose(listed.values(), query), query)


class SuccessFactors:
    name = "successfactors"

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        host = urlsplit(url).hostname or ""
        uses_it = re.search(r"\b(?:successfactors\.(?:com|eu)|jobs2web\.com|rmkcdn\.)", html)
        if not uses_it and not re.search(r"\.successfactors\.(?:com|eu)$", host):
            return None
        return AdapterMatch(self.name, {"host": host})

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        host = token(config, "host")
        page = await self.web.get(f"https://{host}/sitemap.xml")
        if not page.ok:
            raise FetchError("server_error", str(page.status))
        found = [str(tag.get_text(strip=True)) for tag in BeautifulSoup(page.text, "xml")("loc")]
        pattern = re.compile(rf"^https://{re.escape(host)}/job/([^/]+)/(\d+)/?$")
        named = [(unquote(m[1]).replace("-", " "), u) for u in found if (m := pattern.match(u))]
        named.sort(key=lambda item: -title_score(item[0], query.titles))
        jobs = []
        for name, url in named[: min(query.limit, 10)]:
            answer = await self.web.get(url)
            if answer.ok:
                details = read_posting(answer.text, answer.final_url)
                jobs.append(
                    FoundJob(
                        title=details.title or name,
                        url=url,
                        apply_url=details.apply_url,
                        location=details.location,
                        job_id=url.rstrip("/").rsplit("/", 1)[-1],
                        posted_on=details.posted_on,
                        closes_on=details.closes_on,
                        employment_type=details.employment_type,
                        description=details.description_text,
                    )
                )
        return to_candidates(choose(jobs, query), query, listed=False)

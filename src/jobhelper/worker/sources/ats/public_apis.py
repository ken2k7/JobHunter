"""Career systems with a documented public job feed.

Greenhouse, Lever, Ashby, Recruitee, Workable and SmartRecruiters. Field names come from each
provider's documentation, read on 2026-12-24.
"""

from __future__ import annotations

import html
from collections.abc import Iterable
from typing import Any

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.pipeline.text import country_name, html_to_text
from jobhelper.worker.sources.ats.base import (
    AdapterError,
    AdapterMatch,
    FoundJob,
    JobQuery,
    choose,
    find_first,
    to_candidates,
    token,
)
from jobhelper.worker.sources.generic_page import employment_type, parse_date
from jobhelper.worker.sources.web import FetchError, Page, WebFetcher


def rows(value: Any, *names: str) -> list[dict[str, Any]]:
    """The list of jobs inside an answer. Anything else is an error, not "no jobs"."""
    for name in names:
        value = value.get(name) if isinstance(value, dict) else None
    if not isinstance(value, list):
        raise AdapterError("The career system answered in an unknown form")
    return [row for row in value if isinstance(row, dict)]


def read_json(page: Page) -> Any:
    if page.status in {404, 410}:
        raise AdapterError("The career system does not know this company")
    if not page.ok:
        raise FetchError("server_error", str(page.status))
    return page.json()


def text(value: Any) -> str | None:
    return str(value).strip() or None if isinstance(value, (str, int)) else None


def joined(*values: Any) -> str | None:
    parts = [t for t in map(text, values) if t]
    return ", ".join(dict.fromkeys(parts)) or None


class _FeedAdapter:
    """One request returns every job."""

    name = ""
    setting = ""
    patterns: tuple[str, ...] = ()

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        for pattern in self.patterns:
            if found := find_first(pattern, url, html):
                return AdapterMatch(self.name, {self.setting: found})
        return None

    def feed_url(self, config: dict[str, str]) -> str:
        raise NotImplementedError

    def read(self, data: Any) -> Iterable[FoundJob]:
        raise NotImplementedError

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        data = read_json(await self.web.get(self.feed_url(config)))
        return to_candidates(choose(self.read(data), query), query)


class Greenhouse(_FeedAdapter):
    name = "greenhouse"
    setting = "board"
    patterns = (
        r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?[^\"'\s]*?for=([\w.-]+)",
        r"boards-api\.greenhouse\.io/v1/boards/([\w.-]+)",
        r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?!embed\b)([\w.-]+)",
    )

    def feed_url(self, config: dict[str, str]) -> str:
        board = token(config, "board")
        return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"

    def read(self, data: Any) -> Iterable[FoundJob]:
        for row in rows(data, "jobs"):
            location = row.get("location")
            yield FoundJob(
                title=text(row.get("title")) or "",
                url=text(row.get("absolute_url")) or "",
                location=text(location.get("name")) if isinstance(location, dict) else None,
                job_id=text(row.get("requisition_id")) or text(row.get("id")),
                # ``updated_at`` is not the posting date, so it is not used as one.
                posted_on=parse_date(row.get("first_published")),
                closes_on=parse_date(row.get("application_deadline")),
                description=html_to_text(html.unescape(str(row.get("content") or ""))),
            )


class Lever(_FeedAdapter):
    name = "lever"
    setting = "site"
    patterns = (r"(?:jobs|api)(?:\.eu)?\.lever\.co/(?:v0/postings/)?([\w.-]+)",)

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        match = super().detect(url, html)
        if match and find_first(
            r"(?:jobs|api)\.eu\.lever\.co/(?:v0/postings/)?([\w.-]+)", url, html
        ):
            match.config["region"] = "eu"
        return match

    def feed_url(self, config: dict[str, str]) -> str:
        host = "api.eu.lever.co" if config.get("region") == "eu" else "api.lever.co"
        return f"https://{host}/v0/postings/{token(config, 'site')}?mode=json"

    def read(self, data: Any) -> Iterable[FoundJob]:
        for row in rows({"jobs": data}, "jobs"):
            found = row.get("categories")
            groups: dict[str, Any] = found if isinstance(found, dict) else {}
            description = [
                text(row.get("descriptionPlain")),
                *(
                    f"{part.get('text', '')}\n{html_to_text(str(part.get('content') or ''))}"
                    for part in row.get("lists") or []
                    if isinstance(part, dict)
                ),
                text(row.get("additionalPlain")),
            ]
            yield FoundJob(
                title=text(row.get("text")) or "",
                url=text(row.get("hostedUrl")) or "",
                apply_url=text(row.get("applyUrl")),
                location=joined(groups.get("location"), country_name(text(row.get("country")))),
                job_id=text(row.get("id")),
                employment_type=employment_type(groups.get("commitment")),
                description="\n\n".join(part for part in description if part),
            )


class Ashby(_FeedAdapter):
    name = "ashby"
    setting = "board"
    patterns = (r"(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?([\w.-]+)",)

    def feed_url(self, config: dict[str, str]) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{token(config, 'board')}"

    def read(self, data: Any) -> Iterable[FoundJob]:
        for row in rows(data, "jobs"):
            if row.get("isListed") is False:
                continue
            address = row.get("address")
            postal = address.get("postalAddress") if isinstance(address, dict) else None
            country = postal.get("addressCountry") if isinstance(postal, dict) else None
            yield FoundJob(
                title=text(row.get("title")) or "",
                url=text(row.get("jobUrl")) or "",
                apply_url=text(row.get("applyUrl")),
                location=joined(row.get("location"), country_name(text(country))),
                posted_on=parse_date(row.get("publishedAt")),
                employment_type=employment_type(row.get("employmentType")),
                description=text(row.get("descriptionPlain")) or "",
            )


class Recruitee(_FeedAdapter):
    name = "recruitee"
    setting = "company"
    patterns = (r"//(?!www\.|docs\.|api\.|support\.)([\w-]+)\.recruitee\.com",)

    def feed_url(self, config: dict[str, str]) -> str:
        company = token(config, "company")
        if "." in company:
            raise AdapterError("The company setting is not valid")
        return f"https://{company}.recruitee.com/api/offers/"

    def read(self, data: Any) -> Iterable[FoundJob]:
        for row in rows(data, "offers"):
            places = [p for p in row.get("locations") or [] if isinstance(p, dict)]
            shown = [joined(p.get("city"), p.get("country")) for p in places]
            kind = str(row.get("employment_type_code") or "").split("_")[0]
            yield FoundJob(
                title=text(row.get("title")) or "",
                url=text(row.get("careers_url")) or "",
                apply_url=text(row.get("careers_apply_url")),
                location=" / ".join(s for s in shown if s) or None,
                job_id=text(row.get("id")),
                posted_on=parse_date(row.get("published_at")),
                closes_on=parse_date(row.get("close_at")),
                employment_type=employment_type(kind),
                description=html_to_text(str(row.get("description") or "")),
            )


class Workable(_FeedAdapter):
    name = "workable"
    setting = "account"
    patterns = (
        r"apply\.workable\.com/(?:api/v\d/)?(?:widget/)?(?:accounts/)?(?!api\b)([\w-]+)",
        r"www\.workable\.com/api/accounts/([\w-]+)",
        r"//(?!www\.|apply\.|help\.|jobs\.|resources\.)([\w-]+)\.workable\.com",
    )

    def feed_url(self, config: dict[str, str]) -> str:
        account = token(config, "account")
        return f"https://www.workable.com/api/accounts/{account}?details=true"

    def read(self, data: Any) -> Iterable[FoundJob]:
        for row in rows(data, "jobs"):
            # The documentation describes these two the wrong way round in one place, so
            # decide by the address itself.
            pair = [u for u in (text(row.get("url")), text(row.get("application_url"))) if u]
            forms = [u for u in pair if "candidates/new" in u or u.rstrip("/").endswith("/apply")]
            pages = [u for u in pair if u not in forms]
            yield FoundJob(
                title=text(row.get("title")) or "",
                url=next(iter(pages or forms), ""),
                apply_url=next(iter(forms), None),
                location=joined(row.get("city"), row.get("state"), row.get("country")),
                job_id=text(row.get("shortcode")),
                posted_on=parse_date(row.get("published_on")),
                employment_type=employment_type(row.get("employment_type")),
                description=html_to_text(str(row.get("description") or "")),
            )


class SmartRecruiters:
    """The list has no text or links, so each chosen job needs one more request."""

    name = "smartrecruiters"
    page_size = 100
    pages = 5

    def __init__(self, web: WebFetcher) -> None:
        self.web = web

    def detect(self, url: str, html: str) -> AdapterMatch | None:
        pattern = (
            r"(?:careers|jobs|api)\.smartrecruiters\.com/(?:v1/companies/)?"
            r"(?!oneclick-ui\b)([\w.-]+)"
        )
        found = find_first(pattern, url, html)
        return AdapterMatch(self.name, {"company": found}) if found else None

    async def list_jobs(self, config: dict[str, str], query: JobQuery) -> list[CandidateJob]:
        base = f"https://api.smartrecruiters.com/v1/companies/{token(config, 'company')}/postings"
        listed: list[FoundJob] = []
        for number in range(self.pages):
            offset = number * self.page_size
            data = read_json(await self.web.get(f"{base}?limit={self.page_size}&offset={offset}"))
            content = rows(data, "content")
            for row in content:
                place = row.get("location")
                place = place if isinstance(place, dict) else {}
                kind = row.get("typeOfEmployment")
                identifier = text(row.get("id"))
                if identifier:
                    listed.append(
                        FoundJob(
                            title=text(row.get("name")) or "",
                            url="",
                            location=joined(
                                place.get("city"), country_name(text(place.get("country")))
                            ),
                            job_id=identifier,
                            posted_on=parse_date(row.get("releasedDate")),
                            employment_type=employment_type(
                                kind.get("label") if isinstance(kind, dict) else None
                            ),
                        )
                    )
            if offset + len(content) >= int(data.get("totalFound") or 0) or not content:
                break
        chosen = choose(listed, query)
        for job in chosen:
            detail = read_json(
                await self.web.get(f"{base}/{token({'id': job.job_id or ''}, 'id')}")
            )
            job.apply_url = text(detail.get("applyUrl"))
            job.url = text(detail.get("postingUrl")) or job.apply_url or ""
            advert = detail.get("jobAd")
            sections = advert.get("sections") if isinstance(advert, dict) else None
            if isinstance(sections, dict):
                parts = [s.get("text") for s in sections.values() if isinstance(s, dict)]
                job.description = "\n\n".join(html_to_text(str(p)) for p in parts if p)
        return to_candidates(chosen, query)

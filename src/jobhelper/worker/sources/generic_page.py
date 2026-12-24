"""Reads one job page: structured JobPosting data first, then the visible text."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import urljoin

import extruct
import trafilatura
from bs4 import BeautifulSoup

from jobhelper.worker.pipeline.text import clean_text, country_name, html_to_text

_EMPLOYMENT = {
    "fulltime": "full_time",
    "parttime": "part_time",
    "contractor": "contract",
    "contract": "contract",
    "temporary": "temporary",
    "intern": "internship",
    "internship": "internship",
}
_CLOSED = re.compile(
    r"no longer accepting applications|applications? (?:are|is|have|has) (?:now )?(?:been )?closed|"
    r"(?:job|position|vacancy|role|posting) (?:is|has|has been|is now|was) (?:now )?(?:been )?"
    r"(?:closed|filled|expired|removed)|(?:job|position|vacancy|posting) is no longer "
    r"(?:available|active|open)|this (?:job|vacancy) has expired",
    re.IGNORECASE,
)
_WALL = re.compile(
    r"sign in to continue|log in to continue|please (?:sign|log) in|verify you are (?:a )?human|"
    r"are you a robot|unusual traffic|enable javascript|complete the captcha",
    re.IGNORECASE,
)
_APPLY_TEXT = re.compile(r"\bapply\b|\bsubmit (?:your )?application\b", re.IGNORECASE)
_APPLY_BY_EMAIL = re.compile(
    r"(?:send|email|submit|forward)[^.\n]{0,60}(?:resume|cv|application)[^\n]{0,60}@",
    re.IGNORECASE,
)
_DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}[ .]\w{3,9}[ ,.]+\d{4}|\w{3,9} \d{1,2},? \d{4})"
_CLOSING = re.compile(
    rf"(?:closing date|closes on|apply before|apply by|deadline|valid (?:until|through))"
    rf"\W{{0,4}}{_DATE}",
    re.IGNORECASE,
)
_POSTED = re.compile(rf"(?:posted on|date posted|posted|published)\W{{0,4}}{_DATE}", re.IGNORECASE)


@dataclass
class PostingDetails:
    title: str | None = None
    company: str | None = None
    location: str | None = None
    posted_on: date | None = None
    closes_on: date | None = None
    employment_type: str | None = None
    salary_text: str | None = None
    employer_job_id: str | None = None
    description_text: str = ""
    apply_url: str | None = None
    has_apply_route: bool = False
    headings: list[str] = field(default_factory=list)
    visible_text: str = ""
    says_closed: bool = False
    is_wall: bool = False
    structured: bool = False


def parse_date(value: Any) -> date | None:
    """Exact dates only. Unclear ones, such as 03/04/2026, stay unknown."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = re.sub(r"[.,]", " ", value.strip())
    text = " ".join(text.split())
    if match := re.match(r"\d{4}-\d{2}-\d{2}", value.strip()):
        try:
            return date.fromisoformat(match[0])
        except ValueError:
            return None
    for pattern in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(text, pattern).date()  # noqa: DTZ007 - a date has no zone
        except ValueError:
            continue
    return None


def employment_type(value: Any) -> str | None:
    values = value if isinstance(value, list) else [value]
    found = [_EMPLOYMENT.get(re.sub(r"[^a-z]", "", str(v).lower())) for v in values if v]
    return ", ".join(dict.fromkeys(f for f in found if f)) or None


def _nodes(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _nodes(child)


def job_postings(markup: str, url: str) -> list[dict[str, Any]]:
    """Every schema.org JobPosting on a page."""
    try:
        data = extruct.extract(
            markup, base_url=url, syntaxes=["json-ld", "microdata"], uniform=True, errors="ignore"
        )
    except Exception:  # Broken markup can fail in many ways. The visible text is still used.
        return []
    found = []
    for node in _nodes([data.get("json-ld", []), data.get("microdata", [])]):
        kinds = node.get("@type")
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if any(str(kind).rsplit("/", 1)[-1] == "JobPosting" for kind in kinds):
            found.append(node)
    return found


def _text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("value")
    if isinstance(value, list):
        value = value[0] if value else None
        return _text(value) if value else None
    return html_to_text(str(value)).replace("\n", " ").strip() or None if value else None


def _identifier(value: Any) -> str | None:
    """A PropertyValue holds the ID in ``value``. Its ``name`` is only the company."""
    return _text(value.get("value")) if isinstance(value, dict) else _text(value)


def _location(value: Any) -> str | None:
    places = []
    for place in value if isinstance(value, list) else [value]:
        address = place.get("address", place) if isinstance(place, dict) else place
        if isinstance(address, dict):
            names = ("addressLocality", "addressRegion", "addressCountry")
            parts = [_text(address.get(name)) for name in names]
            parts[-1] = country_name(parts[-1])
            text = ", ".join(dict.fromkeys(p for p in parts if p))
        else:
            text = _text(address) or ""
        if text:
            places.append(text)
    return " / ".join(dict.fromkeys(places)) or None


def _salary(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    amount = value.get("value")
    currency = value.get("currency") or ""
    if not isinstance(amount, dict):
        return f"{currency} {amount}".strip() if amount else None
    numbers = [amount.get("minValue"), amount.get("maxValue")]
    numbers = [n for n in dict.fromkeys(numbers) if n] or [amount.get("value")]
    if not numbers[0]:
        return None
    period = {"HOUR": "an hour", "DAY": "a day", "WEEK": "a week", "MONTH": "a month"}.get(
        str(amount.get("unitText", "")).upper(), "a year" if amount.get("unitText") else ""
    )
    return f"{currency} {' to '.join(str(n) for n in numbers)} {period}".strip()


def details_from_structured(data: dict[str, Any]) -> PostingDetails:
    return PostingDetails(
        title=_text(data.get("title")),
        company=_text(data.get("hiringOrganization")),
        location=_location(data.get("jobLocation")),
        posted_on=parse_date(data.get("datePosted")),
        closes_on=parse_date(data.get("validThrough")),
        employment_type=employment_type(data.get("employmentType")),
        salary_text=_salary(data.get("baseSalary")),
        employer_job_id=_identifier(data.get("identifier")),
        description_text=html_to_text(str(data.get("description") or "")),
        structured=True,
    )


def _visible_text(markup: str, soup: BeautifulSoup) -> str:
    extracted = trafilatura.extract(
        markup, favor_recall=True, include_comments=False, include_tables=True
    )
    main = soup.find("main") or soup.body or soup
    whole = html_to_text(str(main))
    # The extractor removes menus from large pages but can also drop lists from small ones.
    if extracted and len(extracted) >= 0.8 * len(whole):
        return clean_text(extracted)
    return whole if len(whole) <= 6000 or not extracted else clean_text(extracted)


def read_posting(markup: str, url: str) -> PostingDetails:
    soup = BeautifulSoup(markup, "lxml")
    structured = job_postings(markup, url)
    visible = _visible_text(markup, soup)
    details = details_from_structured(structured[0]) if structured else PostingDetails()
    if len(details.description_text) < 300 and len(visible) > len(details.description_text):
        details.description_text = visible
    if details.title is None:
        heading = soup.find("h1") or soup.find("title")
        details.title = heading.get_text(" ", strip=True)[:200] if heading else None
    if details.closes_on is None and (match := _CLOSING.search(visible)):
        details.closes_on = parse_date(match[1])
    if details.posted_on is None and (match := _POSTED.search(visible)):
        details.posted_on = parse_date(match[1])

    found = [*soup.find_all("title")[:1], *soup.find_all("h1")[:3]]
    details.headings = [tag.get_text(" ", strip=True)[:300] for tag in found]
    details.visible_text = visible
    whole = soup.get_text(" ", strip=True)
    details.says_closed = bool(_CLOSED.search(whole))
    details.is_wall = bool(_WALL.search(whole)) and len(visible) < 400
    for tag in soup.find_all(["a", "button", "input"]):
        label = tag.get_text(" ", strip=True) or str(
            tag.get("value") or tag.get("aria-label") or ""
        )
        if len(label) > 60 or not _APPLY_TEXT.search(label) or tag.has_attr("disabled"):
            continue
        details.has_apply_route = True
        target = str(tag.get("href") or "")
        if target and not target.startswith(("#", "javascript:", "mailto:")):
            details.apply_url = urljoin(url, target)
            break
    if _APPLY_BY_EMAIL.search(visible):
        details.has_apply_route = True
    return details


def links(markup: str, url: str) -> list[tuple[str, str]]:
    """(address, label) for each normal link on a page."""
    found: dict[str, str] = {}
    for tag in BeautifulSoup(markup, "lxml").find_all("a", href=True):
        target = urljoin(url, str(tag["href"])).split("#")[0]
        if target.startswith(("http://", "https://")):
            label = tag.get_text(" ", strip=True)
            found[target] = max(found.get(target, ""), label, key=len)
    return list(found.items())

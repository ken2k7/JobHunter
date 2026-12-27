"""Creates a tailored resume as a Word file (SPEC.md Section 14.3).

Employers, titles, dates, education and certificates come from the approved profile, never from
an AI answer. The contact details are added here, on Dad's laptop.
"""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from typing import Any

from jobhelper.shared.models import (
    Certification,
    ContactDetails,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.paths import resource_folder

TEMPLATE = "resume_default.docx"
MOST_PAGES = 2
LINE_LENGTH = 90  # Letters that fit on one line of contact details.
DASH = "\u2013"
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_JOINERS = "\u200c\u200d"  # Some scripts need these two invisible characters.


def clean(text: str | None) -> str:
    """One line of visible text. Hidden and control characters can break a Word file."""
    text = unicodedata.normalize("NFC", text or "")
    kept = "".join(
        c if c in _JOINERS or unicodedata.category(c)[0] != "C" else " " if c.isspace() else ""
        for c in text
    )
    kept = re.sub(r"\s+", " ", kept).strip()
    return "" if kept.casefold() == "unknown" else kept


def sentence(text: str) -> str:
    """Profile facts often have no full stop, and rewritten ones do. All lines should match."""
    text = clean(text)
    return text if not text or text[-1] in ".!?:;\u2026" else f"{text}."


def day_text(value: str | None) -> str:
    """ "2019-03" is "March 2019". An unknown date stays empty."""
    if not value or value == "unknown":
        return ""
    year, _, month = value.partition("-")
    return f"{MONTHS[int(month) - 1]} {year}" if month else year


def period(start: str | None, end: str | None, *, is_job: bool = False) -> str:
    """Never guesses: a date that is not known is left out."""
    first, last = day_text(start), day_text(end)
    if is_job and end is None:
        last = "Present"
    if first and last and first != last:
        return f"{first} {DASH} {last}"
    if last:
        return f"Until {last}" if is_job and end is not None and not first else last
    return f"Started {first}" if first else ""


def _joined(separator: str, *parts: str | None) -> str:
    return separator.join(text for part in parts if (text := clean(part)))


def _place(contact: ContactDetails) -> str:
    """The street address and the city, without saying the city twice."""
    address, city = clean(contact.address), clean(contact.city_country)
    if city and address.casefold().endswith(city.casefold()):
        return address
    town, comma, country = city.partition(",")
    if comma and address.casefold().endswith(town.casefold()):
        return f"{address},{country}"
    return _joined(", ", address, city)


def contact_lines(contact: ContactDetails) -> list[str]:
    parts = [
        _place(contact),
        clean(contact.phone),
        clean(contact.email),
        clean(contact.linkedin_url),
        *(clean(link) for link in contact.other_links),
    ]
    lines: list[str] = []
    for part in filter(None, parts):
        if lines and len(lines[-1]) + len(part) + 3 <= LINE_LENGTH:
            lines[-1] += f" | {part}"
        else:
            lines.append(part)
    return lines


def _certificate(item: Certification) -> str:
    text = _joined(", ", item.name, item.issuer, day_text(item.year))
    until = day_text(item.expires)
    return f"{text} (valid until {until})" if until else text


def resume_content(
    resume: TailoredResume, profile: Profile, contact: ContactDetails
) -> dict[str, Any]:
    """The words for each place in the template. Empty parts are left out of the file."""
    points = {part.experience_id: part.bullets for part in resume.experience}
    skills = {item.id: item for item in profile.skills}
    education = {item.id: item for item in profile.education}
    certificates = {item.id: item for item in profile.certifications}
    languages = {item.id: item for item in profile.languages}
    return {
        "name": clean(contact.full_name),
        "contact": "\n".join(contact_lines(contact)),
        "headline": clean(resume.headline.text).rstrip("."),
        "summary": " ".join(sentence(line.text) for line in resume.summary),
        "skills": ", ".join(clean(skills[name].name) for name in resume.skill_ids),
        "experience": [
            {
                "title": clean(job.title),
                "place": _joined(
                    " | ",
                    _joined(", ", job.employer, job.location),
                    period(job.start, job.end, is_job=True),
                ),
                "points": [sentence(point.text) for point in points.get(job.id, [])],
            }
            for job in profile.experience
        ],
        "education": [
            {
                "title": clean(item.qualification),
                "place": _joined(" | ", item.institution, period(item.start, item.end)),
            }
            for item in (education[name] for name in resume.education_ids)
        ],
        "certifications": [_certificate(certificates[name]) for name in resume.certification_ids],
        "languages": ", ".join(
            f"{clean(item.name)} ({level})" if (level := clean(item.level)) else clean(item.name)
            for item in (languages[name] for name in resume.language_ids)
        ),
    }


def set_properties(document: Any, contact: ContactDetails, now: datetime) -> None:
    name = clean(contact.full_name)
    properties = document.core_properties
    properties.title = f"Resume {DASH} {name}"[:255]
    properties.author = properties.last_modified_by = name[:255]
    properties.comments = properties.keywords = properties.subject = properties.category = ""
    properties.created = properties.modified = now
    properties.revision = 1


def make_resume(
    resume: TailoredResume, profile: Profile, contact: ContactDetails, now: datetime
) -> bytes:
    from docxtpl import DocxTemplate  # Slow to load, so not when the app starts.
    from jinja2 import Environment, StrictUndefined

    template = DocxTemplate(resource_folder("templates") / TEMPLATE)
    # ``autoescape`` keeps "R&D" and "<" as plain text.
    words = Environment(autoescape=True, undefined=StrictUndefined)
    template.render(resume_content(resume, profile, contact), words)
    # Not ``get_docx()``, which would load the empty template again.
    set_properties(template.docx, contact, now)
    file = io.BytesIO()
    template.save(file)
    return file.getvalue()


def shorter(resume: TailoredResume) -> TailoredResume | None:
    """Without the last point of the oldest job that has more than one.

    The most useful points come first, and every job stays. ``None`` means that nothing is left
    to remove.
    """
    for index in reversed(range(len(resume.experience))):
        part = resume.experience[index]
        if len(part.bullets) > 1:
            cut = TailoredExperience(experience_id=part.experience_id, bullets=part.bullets[:-1])
            jobs = [*resume.experience[:index], cut, *resume.experience[index + 1 :]]
            return resume.model_copy(update={"experience": jobs})
    return None

"""The Word file: it opens, it can be read, and it hides nothing (SPEC.md Sections 14.3, 21.1)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import UTC, date, datetime
from typing import Any

import pytest
from docx import Document
from docx.shared import Cm, Pt
from hypothesis import given, settings
from hypothesis import strategies as st

from jobhelper.app.documents.resume import (
    clean,
    contact_lines,
    make_resume,
    period,
    sentence,
    shorter,
)
from jobhelper.app.services.resume_text import extract_text
from jobhelper.shared.models import CitedText, ContactDetails, Profile, TailoredResume
from jobhelper.shared.paths import resource_folder
from jobhelper.shared.truth import base_resume

NOW = datetime(2026, 12, 26, 9, 30, tzinfo=UTC)
FIXTURES = resource_folder("fixtures")


def load(path: str) -> Any:
    return json.loads((FIXTURES / path).read_text(encoding="utf-8"))


PROFILE = Profile.model_validate(load("sample_person/profile.json"))
SPARSE = Profile.model_validate(load("sample_person/profile_sparse.json"))
SAM = ContactDetails.model_validate(load("sample_person/contact.json"))
RESUMES = {
    name: TailoredResume.model_validate(content["resume"])
    for name, content in load("sample_jobs/result.json").items()
    if name.startswith("jobs/")
}
BASE = base_resume(PROFILE, date(2026, 12, 24))


def lines(data: bytes) -> list[tuple[str, str]]:
    return [(p.style.name, p.text) for p in Document(io.BytesIO(data)).paragraphs]


def texts(data: bytes, style: str) -> list[str]:
    return [text for name, text in lines(data) if name == style]


# --- What it says ---


@pytest.mark.parametrize("name", RESUMES)
def test_every_sample_resume_says_exactly_its_tailored_text(name: str) -> None:
    resume = RESUMES[name]
    data = make_resume(resume, PROFILE, SAM, NOW)
    assert texts(data, "Title") == ["Sam Rivera"]
    assert texts(data, "Subtitle") == [resume.headline.text.rstrip(".")]
    points = [sentence(point.text) for job in resume.experience for point in job.bullets]
    assert texts(data, "List Bullet") == [
        *points,
        *["Forklift Operator Licence, Example Safety Board, 2021"][: len(resume.certification_ids)],
    ]
    [summary] = [text for style, text in lines(data) if style == "Normal"][:1]
    assert summary == " ".join(sentence(line.text) for line in resume.summary)


def test_the_parts_are_in_the_order_of_the_spec() -> None:
    data = make_resume(BASE, PROFILE, SAM, NOW)
    assert texts(data, "Heading 1") == [
        "Summary",
        "Key skills",
        "Experience",
        "Education",
        "Certifications",
        "Languages",
    ]
    assert [style for style, _ in lines(data)][:4] == [
        "Title",
        "Contact details",
        "Subtitle",
        "Heading 1",
    ]


def test_employers_titles_and_dates_come_from_the_profile() -> None:
    data = make_resume(BASE, PROFILE, SAM, NOW)
    assert texts(data, "Heading 2") == [
        *(job.title for job in PROFILE.experience),
        "Diploma in Logistics",
    ]
    assert texts(data, "Place and dates") == [
        "Example Freight Co, Doha, Qatar | March 2019 \u2013 Present",
        "Sample Cargo LLC, Doha, Qatar | May 2016 \u2013 February 2019",
        "Demo Haulage, Al Rayyan, Qatar | June 2014 \u2013 April 2016",
        "Example Technical College | 2008 \u2013 2010",
    ]


def test_the_contact_details_are_there() -> None:
    [contact] = texts(make_resume(BASE, PROFILE, SAM, NOW), "Contact details")
    for value in (SAM.email, SAM.phone, SAM.address, SAM.linkedin_url):
        assert value is not None
        assert value in contact


def test_the_apps_own_reader_can_read_it_back() -> None:
    text = extract_text("Resume.docx", make_resume(BASE, PROFILE, SAM, NOW))
    for part in ("Sam Rivera", "sam.rivera@example.com", "- Supervised a team of 18", "Languages"):
        assert part in text


def test_empty_parts_are_left_out() -> None:
    nothing = SPARSE.model_copy(
        update={"summary_facts": [], "skills": [], "education": [], "languages": []}
        | {"certifications": [], "experience": []}
    )
    data = make_resume(
        base_resume(nothing, date(2026, 12, 24)),
        nothing,
        ContactDetails(full_name="Sam Rivera"),
        NOW,
    )
    assert [text for _, text in lines(data)] == ["Sam Rivera", "", clean(nothing.headline)]


@pytest.mark.parametrize(
    ("start", "end", "job", "other"),
    [
        ("2019-03", None, "March 2019 \u2013 Present", "Started March 2019"),
        ("2016-05", "2019-02", "May 2016 \u2013 February 2019", "May 2016 \u2013 February 2019"),
        ("2016", "unknown", "Started 2016", "Started 2016"),
        (None, "2019-12", "Until December 2019", "December 2019"),
        ("unknown", "unknown", "", ""),
        (None, None, "Present", ""),
        ("2018", "2018", "2018", "2018"),
    ],
)
def test_dates_are_never_guessed(start: str | None, end: str | None, job: str, other: str) -> None:
    assert period(start, end, is_job=True) == job
    assert period(start, end) == other


@pytest.mark.parametrize(
    ("address", "city", "place"),
    [
        ("Villa 12, Doha", "Doha, Qatar", "Villa 12, Doha, Qatar"),
        ("Villa 12, Doha, Qatar", "Doha, Qatar", "Villa 12, Doha, Qatar"),
        ("Villa 12", "Doha, Qatar", "Villa 12, Doha, Qatar"),
        (None, "Doha, Qatar", "Doha, Qatar"),
        ("Villa 12", None, "Villa 12"),
    ],
)  # fmt: skip
def test_the_city_is_not_said_twice(address: str | None, city: str | None, place: str) -> None:
    contact = ContactDetails(full_name="Sam Rivera", address=address, city_country=city)
    assert contact_lines(contact) == [place]


# --- How it looks ---


def test_the_page_follows_the_design() -> None:
    document = Document(io.BytesIO(make_resume(BASE, PROFILE, SAM, NOW)))
    [section] = document.sections
    assert abs(section.page_width - Cm(21)) < Cm(0.01)
    assert abs(section.page_height - Cm(29.7)) < Cm(0.01)
    for margin in (
        section.left_margin,
        section.right_margin,
        section.top_margin,
        section.bottom_margin,
    ):
        assert abs(margin - Cm(2)) < Cm(0.01)
    sizes = {s.name: s.font.size for s in document.styles if s.font.size}
    headings = {name: size for name, size in sizes.items() if name in HEADINGS}
    assert set(headings) == HEADINGS
    assert all(Pt(11.5) <= size <= Pt(14) for size in headings.values())
    assert {size for name, size in sizes.items() if name not in HEADINGS} == {Pt(11)}
    # Nothing in the text itself changes a size or font.
    assert all(run.font.size is None and run.font.name is None for run in all_runs(document))
    xml = document.styles.element.xml
    assert set(re.findall(r'w:ascii="([^"]+)"', xml)) == {"Calibri"}
    assert xml.count("<w:pBdr>") == 1


HEADINGS = {"Title", "Subtitle", "Heading 1", "Heading 2"}


def all_runs(document: Any) -> list[Any]:
    return [run for paragraph in document.paragraphs for run in paragraph.runs]


# --- What it must not hold ---


def test_nothing_is_hidden_in_the_file() -> None:
    data = make_resume(BASE, PROFILE, SAM, NOW)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        # No comments, pictures, earlier versions, custom data or links to other files.
        assert set(archive.namelist()) == {
            "[Content_Types].xml",
            "_rels/.rels",
            "docProps/app.xml",
            "docProps/core.xml",
            "word/_rels/document.xml.rels",
            "word/document.xml",
            "word/numbering.xml",
            "word/settings.xml",
            "word/styles.xml",
        }
        body = archive.read("word/document.xml").decode()
        everything = "".join(archive.read(name).decode() for name in archive.namelist())
    for tag in ("vanish", "tbl", "drawing", "pict", "txbxContent", "ins ", "del ", "comment"):
        assert f"<w:{tag}" not in body
    assert "{{" not in everything
    assert "{%" not in everything
    assert "Job Helper" not in everything
    assert "python-docx" not in everything


def test_title_and_author_are_set() -> None:
    properties = Document(io.BytesIO(make_resume(BASE, PROFILE, SAM, NOW))).core_properties
    assert properties.title == "Resume \u2013 Sam Rivera"
    assert (properties.author, properties.last_modified_by) == ("Sam Rivera", "Sam Rivera")
    assert (properties.comments, properties.keywords, properties.subject) == ("", "", "")
    assert properties.created == NOW.replace(tzinfo=properties.created.tzinfo)


# --- Text that could break it ---


def with_headline(text: str) -> TailoredResume:
    return BASE.model_copy(update={"headline": CitedText(text=text, source_ids=["S1"])})


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("R&D <b>lead</b> & \"planning\"", "R&D <b>lead</b> & \"planning\""),
        ("{{ name }} {% for x in y %} {# note #}", "{{ name }} {% for x in y %} {# note #}"),
        ("Line one\nline\ttwo\x0b\x0cthree", "Line one line two three"),
        ("In\u200bvis\u202eible\x00\ufeff", "Invisible"),
        ("\u0645\u0634\u0631\u0641", "\u0645\u0634\u0631\u0641"),
        ("Caf\u0065\u0301 \U0001f69a", "Caf\u00e9 \U0001f69a"),
    ],
)  # fmt: skip
def test_strange_text_stays_plain_text(text: str, shown: str) -> None:
    data = make_resume(with_headline(text), PROFILE, SAM, NOW)
    assert texts(data, "Subtitle") == [shown]


@settings(deadline=None, max_examples=60)
@given(st.text(min_size=1, max_size=60))
def test_any_text_gives_a_file_that_opens(text: str) -> None:
    if not text.strip():
        return
    contact = SAM.model_copy(update={"full_name": text})
    assert texts(make_resume(BASE, PROFILE, contact, NOW), "Title") == [clean(text)]


# --- Two pages ---


def test_the_oldest_points_go_first_and_every_job_stays() -> None:
    counts = []
    resume: TailoredResume | None = BASE
    while resume is not None:
        counts.append([len(job.bullets) for job in resume.experience])
        shortest, resume = resume, shorter(resume)
    assert counts == [[6, 3, 2], [6, 3, 1], [6, 2, 1], [6, 1, 1]] + [
        [n, 1, 1] for n in (5, 4, 3, 2, 1)
    ]
    assert [job.bullets[0] for job in shortest.experience] == [
        job.bullets[0] for job in BASE.experience
    ]

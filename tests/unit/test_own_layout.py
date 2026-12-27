"""Tailored resumes in Dad's own Word file (SPEC.md Section 14.3), with fictional files."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from jobhelper.app.documents.own_layout import LayoutError, OwnLayout, _with_new_words
from jobhelper.app.documents.paragraphs import paragraphs_in, text_of
from jobhelper.app.services.resume_text import extract_text
from jobhelper.shared.models import CitedText, ContactDetails, Profile, TailoredResume
from jobhelper.shared.truth import Addition, base_resume
from tests import own_resumes
from tests.own_resumes import CONTACT, LAYOUTS, PROFILE

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
HEADLINE = "Shift and dispatch supervisor for logistics teams"
REWORDED = "Supervised 18 staff across two shifts"
# The order and the words of the tailored resume, for each job.
POINTS = [
    [
        REWORDED,
        "Reduced late dispatches by 22% in one year",
        "Gave safety introductions to new warehouse staff",
        "Led monthly stock counts and followed up differences",
        "Planned daily routes for 25 delivery vehicles",
        "Prepared weekly performance reports in Microsoft Excel",
    ],
    [
        "Led a team of 9 receiving and storing goods",
        "Trained 14 new starters in forklift safety",
        "Helped move 4,000 pallets to a new warehouse",
    ],
    [
        "Prepared delivery papers for 30 drivers a day",
        "Updated customers when deliveries were late",
    ],
]
OLD = "Supervised a team of 18 across two shifts"


def tailored(**changes: Any) -> TailoredResume:
    """The headline, one point and the order of three lists are different."""
    base = base_resume(profile())
    facts = {fact["text"]: fact["id"] for job in PROFILE["experience"] for fact in job["bullets"]}
    facts[REWORDED] = facts[OLD]
    answer = {
        **base.model_dump(mode="json"),
        "headline": {"text": HEADLINE, "source_ids": ["S1", "E1"]},
        "summary": [line.model_dump(mode="json") for line in reversed(base.summary)],
        "experience": [
            {
                "experience_id": job["id"],
                "bullets": [{"text": text, "source_ids": [facts[text]]} for text in points],
            }
            for job, points in zip(PROFILE["experience"], POINTS, strict=True)
        ],
        "skill_ids": ["K3", "K2", "K4", "K1", "K5"],
    }
    return TailoredResume.model_validate({**answer, **changes})


def profile(**changes: Any) -> Profile:
    return Profile.model_validate({**PROFILE, **changes})


def open_layout(
    folder: Path, data: bytes, facts: Profile | None = None, **contact: Any
) -> OwnLayout:
    file = folder / "resume.docx"
    file.write_bytes(data)
    details = ContactDetails.model_validate({**CONTACT, **contact})
    return OwnLayout(file, extract_text(file.name, data), facts or profile(), details)


def lines(data: bytes) -> list[str]:
    body = Document(io.BytesIO(data)).element.body
    return [text.strip() for p in paragraphs_in(body) if (text := text_of(p)).strip()]


def bare(line: str) -> str:
    return line.lstrip("\u2022- \t").rstrip(".")


def paragraph(data: bytes, text: str) -> Any:
    body = Document(io.BytesIO(data)).element.body
    return next(p for p in paragraphs_in(body) if text in text_of(p))


def looks(element: Any) -> list[tuple[str, str]]:
    """The text of each run with the names of its settings."""
    found = []
    for run in element.iter(qn("w:r")):
        look = run.find(qn("w:rPr"))
        names = "" if look is None else " ".join(child.tag.split("}")[1] for child in look)
        found.append(("".join(t.text or "" for t in run.iter(qn("w:t"))), names))
    return found


# --- Every layout -------------------------------------------------------------------------


@pytest.mark.parametrize("name", LAYOUTS)
def test_only_the_tailored_lines_change(tmp_path: Path, name: str) -> None:
    before = LAYOUTS[name]()
    layout = open_layout(tmp_path, before)
    after, written = layout.make(tailored(), NOW)
    old, new = lines(before), lines(after)
    text = " ".join(bare(line) for line in new)
    for points in POINTS:
        assert all(text.count(point) == 1 for point in points)
    assert OLD not in text
    assert PROFILE["headline"].casefold() not in text.casefold()
    # Nothing is lost, and there is no gap: every other word is still there.
    assert len(new) == len("\n".join(old).split("\n"))
    changed = {PROFILE["headline"].casefold(), OLD.casefold()}
    changed |= {fact["text"].casefold() for fact in PROFILE["summary_facts"]}
    changed |= {skill["name"].casefold() for skill in PROFILE["skills"]}
    others = [
        bare(part)
        for line in old
        for part in re.split(r"\n|(?<=[.]) ", line)
        if not any(fact in part.casefold() for fact in changed)
    ]
    assert others
    assert all(part in text for part in others)
    assert layout.not_found == []
    # The list of changes for Dad is made from this, so it must say what is in the file.
    assert [sorted(b.text for b in part.bullets) for part in written.experience] == [
        sorted(points) for points in POINTS
    ]
    points = {line for part in POINTS for line in part}
    order = [bare(line) for line in new if bare(line) in points]
    assert order in ([], [b.text for part in written.experience for b in part.bullets])


@pytest.mark.parametrize("name", LAYOUTS)
def test_an_unchanged_resume_keeps_every_line(tmp_path: Path, name: str) -> None:
    before = LAYOUTS[name]()
    same = base_resume(profile())
    after, written = open_layout(tmp_path, before).make(same, NOW)
    assert "\n".join(lines(after)).split("\n") == "\n".join(lines(before)).split("\n")
    assert written == same


@pytest.mark.parametrize("name", LAYOUTS)
def test_a_line_that_dad_adds_looks_like_the_others(tmp_path: Path, name: str) -> None:
    said = Addition(id="N1", place="E3", text="Checked two warehouses every night")
    skill = Addition(id="N2", place="skills", text="Cold storage")
    resume = base_resume(profile())
    line = CitedText(text=said.text, source_ids=["N1"])
    resume.experience[2].bullets.insert(1, line)
    resume.skill_ids.append("N2")
    after, written = open_layout(tmp_path, LAYOUTS[name]()).make(resume, NOW, [said, skill])
    text = "\n".join(lines(after))
    assert text.count(said.text) == 1
    assert text.index("Demo Haulage") < text.index(said.text)
    assert text.index("delivery papers") < text.index(said.text) < text.index("Updated customers")
    assert written.experience[2].bullets == resume.experience[2].bullets
    assert text.count("Cold storage") == 1
    assert "N2" in written.skill_ids


@pytest.mark.parametrize("name", LAYOUTS)
def test_new_words_and_a_new_line_in_the_same_part_are_both_there(
    tmp_path: Path, name: str
) -> None:
    """Dad's file can have sentences in one paragraph. Every change builds on the one before."""
    said = [
        Addition(id=f"N{number}", place=place, text=f"Checked {number} warehouses every night")
        for number, place in enumerate(("summary", "E1", "E1", "E3"), start=1)
    ]
    resume = base_resume(profile())
    old = resume.summary[0].text, resume.experience[0].bullets[1].text
    resume.summary[0] = CitedText(text="Trusted leader of day and night teams", source_ids=["S1"])
    resume.experience[0].bullets[1] = CitedText(text="Cut late dispatches", source_ids=["E1B2"])
    del resume.experience[2].bullets[0]
    for item in said:
        line = CitedText(text=item.text, source_ids=[item.id])
        places = {"summary": resume.summary, "E1": resume.experience[0].bullets}
        places.get(item.place, resume.experience[2].bullets).append(line)
    after, written = open_layout(tmp_path, LAYOUTS[name]()).make(resume, NOW, said, ["E3B1"])
    text = "\n".join(lines(after))
    for part in (*(item.text for item in said), "Trusted leader of day", "Cut late dispatches"):
        assert text.count(part) == 1, part
    for gone in (*old, "Prepared delivery papers"):
        assert gone not in text
    assert written.experience == resume.experience


@pytest.mark.parametrize("name", LAYOUTS)
def test_only_what_dad_wants_out_goes(tmp_path: Path, name: str) -> None:
    before = LAYOUTS[name]()
    resume = base_resume(profile())
    first = resume.experience[0]
    gone = first.bullets.pop(3).text
    resume.skill_ids.remove("K5")
    # Without a clear wish, a missing line stays where it is.
    layout = open_layout(tmp_path, before)
    same, written = layout.make(resume, NOW)
    assert "\n".join(lines(same)).split("\n") == "\n".join(lines(before)).split("\n")
    assert written.experience == base_resume(profile()).experience
    after, written = layout.make(resume, NOW, (), {"E1B4", "K5"})
    text = " ".join(lines(after))
    assert gone not in text
    assert [line.source_ids[0] for line in written.experience[0].bullets].count("E1B4") == 0
    assert all(line.text in text for part in resume.experience for line in part.bullets)
    assert "K5" not in written.skill_ids
    assert [bare(line) for line in lines(after)].count("Microsoft Excel") == 0


# --- The look -----------------------------------------------------------------------------


def test_points_keep_their_style_and_the_space_below_the_last_one(tmp_path: Path) -> None:
    after, _ = open_layout(tmp_path, own_resumes.two_columns()).make(tailored(), NOW)
    first = paragraph(after, POINTS[0][0])
    assert first.pPr.pStyle.val == "ListBullet"
    assert {look for _, look in looks(first)} == {"color"}
    spaces = [paragraph(after, point).pPr.spacing for point in POINTS[0]]
    assert [space is not None for space in spaces] == [*[False] * 5, True]
    assert "Georgia" in Document(io.BytesIO(after)).styles["Normal"].font.name


def test_pictures_colours_and_the_header_stay(tmp_path: Path) -> None:
    before = own_resumes.two_columns()
    after, _ = open_layout(tmp_path, before).make(tailored(), NOW)
    document = Document(io.BytesIO(after))
    assert len(document.inline_shapes) == 1
    assert CONTACT["email"] in document.sections[0].header.paragraphs[0].text
    assert 'w:fill="DCE6F1"' in document.element.xml
    headline = looks(paragraph(after, HEADLINE))
    assert headline == [(HEADLINE, "i color sz")]


def test_a_bold_start_capitals_and_the_full_stop_stay(tmp_path: Path) -> None:
    after, _ = open_layout(tmp_path, own_resumes.typed_points()).make(tailored(), NOW)
    assert HEADLINE.upper() in lines(after)
    reworded = [run for run in looks(paragraph(after, "18 staff")) if run[0].strip("\u2022\t ")]
    assert reworded == [("Supervised", "b"), (" 18 staff across two shifts.", "")]
    assert "Supervised 18 staff across two shifts." in " ".join(lines(after))
    skills = looks(paragraph(after, "Key skills"))
    assert skills[0] == ("Key skills: ", "b")
    assert skills[1][0].startswith("Team supervision | Route planning | ")


def test_points_stay_below_their_own_caption(tmp_path: Path) -> None:
    layout = open_layout(tmp_path, own_resumes.typed_points())
    after, written = layout.make(tailored(), NOW)
    new = [bare(line) for line in lines(after)]
    caption = new.index("Other duties:")
    assert new[caption - 1] == POINTS[0][4]
    assert new[caption + 1 : caption + 4] == [POINTS[0][2], POINTS[0][3], POINTS[0][5]]
    assert [b.source_ids[0] for b in written.experience[0].bullets] == [
        *("E1B1", "E1B2", "E1B3"),
        *("E1B5", "E1B4", "E1B6"),
    ]
    # Without a point below it, the caption goes too.
    resume = tailored()
    del resume.experience[0].bullets[2:4]
    del resume.experience[0].bullets[-1]
    left_out = {"E1B4", "E1B5", "E1B6"}
    assert "Other duties:" not in lines(layout.make(resume, NOW, (), left_out)[0])


def test_the_old_words_are_not_hidden_in_a_text_box(tmp_path: Path) -> None:
    after, _ = open_layout(tmp_path, own_resumes.boxes()).make(tailored(), NOW)
    xml = Document(io.BytesIO(after)).element.xml
    assert (HEADLINE in xml, PROFILE["headline"] in xml, "Fallback" in xml) == (True, False, False)
    assert "<w:sdtContent/>" not in xml


def test_the_author_is_dad(tmp_path: Path) -> None:
    after, _ = open_layout(tmp_path, own_resumes.sentences()).make(tailored(), NOW)
    properties = Document(io.BytesIO(after)).core_properties
    assert (properties.author, properties.comments) == ("Sam Rivera", "")


def test_comments_deleted_and_hidden_words_are_not_in_the_copy(tmp_path: Path) -> None:
    document = Document(io.BytesIO(own_resumes.two_columns()))
    cell = document.tables[0].rows[0].cells[1]
    last = cell.add_paragraph("Certificate of Example")
    document.add_comment(last.runs, "Is this true?", author="A friend")
    names = nsdecls("w")
    old = '<w:r><w:delText xml:space="preserve">Fired in 2015</w:delText></w:r>'
    last._p.append(parse_xml(f'<w:del {names} w:id="901" w:author="A friend">{old}</w:del>'))
    new = "<w:r><w:t>, with honours</w:t></w:r>"
    last._p.append(parse_xml(f'<w:ins {names} w:id="902" w:author="A friend">{new}</w:ins>'))
    last.add_run("Secret note").font.hidden = True
    after, _ = open_layout(tmp_path, own_resumes.saved(document)).make(tailored(), NOW)
    assert "Certificate of Example, with honours" in lines(after)
    with zipfile.ZipFile(io.BytesIO(after)) as package:
        everything = "".join(
            package.read(name).decode("utf-8", "replace") for name in package.namelist()
        )
    for word in ("Is this true", "A friend", "Fired in 2015", "Secret note"):
        assert word not in everything


# --- What the file does not have ----------------------------------------------------------


def test_a_file_without_a_headline_or_summary_gets_none(tmp_path: Path) -> None:
    facts = profile(headline="Logistics professional", summary_facts=[])
    data = own_resumes.sentences()
    after, written = open_layout(tmp_path, data, facts).make(tailored(), NOW)
    assert (written.headline.text, written.summary) == ("Logistics professional", [])
    assert HEADLINE not in " ".join(lines(after))


def test_a_new_fact_gets_a_place_and_nothing_else_goes(tmp_path: Path) -> None:
    """Dad added a point to his first job in Job Helper. Two others are only in his file."""
    jobs = json.loads(json.dumps(PROFILE["experience"]))
    added = {"id": "E1B9", "text": "Managed the night shift in Ramadan"}
    jobs[0]["bullets"] = [*jobs[0]["bullets"][1:-1], added]
    facts = profile(experience=jobs)
    layout = open_layout(tmp_path, own_resumes.two_columns(), facts)
    after, _ = layout.make(base_resume(facts), NOW)
    new = [bare(line) for line in lines(after)]
    missing = [OLD, "Prepared weekly performance reports in Microsoft Excel"]
    assert added["text"] in new
    assert all(line in new for line in missing)
    assert layout.not_in_profile[: len(missing)] == missing


def test_a_corrected_point_replaces_the_old_one(tmp_path: Path) -> None:
    jobs = json.loads(json.dumps(PROFILE["experience"]))
    jobs[0]["bullets"][0]["text"] = "Supervised a team of 20 in three shifts"
    facts = profile(experience=jobs)
    after, _ = open_layout(tmp_path, own_resumes.two_columns(), facts).make(base_resume(facts), NOW)
    text = " ".join(lines(after))
    assert "Supervised a team of 20 in three shifts" in text
    assert OLD not in text


def test_projects_with_their_own_headings_stay_in_their_place(tmp_path: Path) -> None:
    """The points of a project may change places, but never go to another project."""
    document = Document(io.BytesIO(own_resumes.simple()))
    projects = {
        "Falcon stock tool (2023)": ["Built a stock list for 9 sites", "Trained 40 people"],
        "Night delivery trial (2021)": ["Tested 3 routes at night", "Wrote the final report"],
    }
    document.add_paragraph("PROJECTS")
    for name, points in projects.items():
        document.add_paragraph(name)
        for point in points:
            document.add_paragraph(point, style="List Bullet")
    items = [point for points in projects.values() for point in points]
    section = {
        "id": "P1",
        "title": "Projects",
        "items": [{"id": f"P1B{n}", "text": text} for n, text in enumerate(items, start=1)],
    }
    facts = profile(other_sections=[section])
    resume = base_resume(facts)
    resume.other_sections[0].lines = [resume.other_sections[0].lines[n] for n in (3, 1, 0, 2)]
    resume.other_sections[0].lines[3] = CitedText(
        text="Tested three night routes", source_ids=["P1B3"]
    )
    layout = open_layout(tmp_path, own_resumes.saved(document), facts)
    after, written = layout.make(resume, NOW)
    new = [bare(line) for line in lines(after)]
    start = new.index("Falcon stock tool (2023)")
    assert new[start:] == [
        "Falcon stock tool (2023)",
        "Trained 40 people",
        "Built a stock list for 9 sites",
        "Night delivery trial (2021)",
        "Wrote the final report",
        "Tested three night routes",
    ]
    assert [line.text for line in written.other_sections[0].lines] == [
        *new[start + 1 : start + 3],
        *new[start + 4 :],
    ]


@pytest.mark.parametrize(
    ("line", "fact", "new", "expected"),
    [
        ("Led 9 people.", "Led 9 people", "Led nine people", "Led nine people."),
        # Words that only the file has may not get lost.
        ("Led 9 people, also at night", "Led 9 people", "Led nine staff", None),
        ("Led 9 people. Moved goods.", "Moved goods", "Moved stock", "Led 9 people. Moved stock."),
        ("With 9 years in fleet work", "9 years in fleet work", "Fleet work: 9 years", None),
        ("led 9 people", "Led 9 people", "Managed 9 people", "managed 9 people"),
        ("Led 8 people daily", "Led 9 people daily", "Led 9 people daily", "Led 9 people daily"),
    ],
)
def test_new_words_inside_a_line(line: str, fact: str, new: str, expected: str | None) -> None:
    assert _with_new_words(line, fact, new) == expected


def test_the_same_words_in_two_jobs_are_kept_apart(tmp_path: Path) -> None:
    jobs = json.loads(json.dumps(PROFILE["experience"]))
    jobs[2]["bullets"][0]["text"] = jobs[1]["bullets"][0]["text"]
    document = Document(io.BytesIO(own_resumes.typed_points()))
    for line in document.paragraphs:
        if "Prepared delivery papers" in line.text:
            line.runs[1].text, line.runs[2].text = (
                "Led",
                " a team of 9 receiving and storing goods.",
            )
    facts = profile(experience=jobs)
    resume = base_resume(facts)
    resume.experience[1].bullets[0].text = "Led 9 people receiving and storing goods"
    after, _ = open_layout(tmp_path, own_resumes.saved(document), facts).make(resume, NOW)
    new = [bare(line) for line in lines(after)]
    first, second = (new.index(f"{job['employer']}, {job['location']}") for job in jobs[1:])
    assert first < new.index("Led 9 people receiving and storing goods") < second
    assert second < new.index("Led a team of 9 receiving and storing goods")


# --- Files that cannot be used ------------------------------------------------------------


def changed_job(**changes: Any) -> Callable[[], Profile]:
    return lambda: profile(
        experience=[{**PROFILE["experience"][0], **changes}, *PROFILE["experience"][1:]]
    )


@pytest.mark.parametrize("name", LAYOUTS)
@pytest.mark.parametrize(
    ("facts", "contact", "kind"),
    [
        (changed_job(employer="Imaginary Shipping"), {}, "job"),
        (changed_job(start="2018-03"), {}, "dates"),
        (changed_job(bullets=[{"id": "E1B1", "text": "Baked bread every day"}]), {}, "points"),
        (profile, {"email": "sam@new.example.com"}, "email"),
        (profile, {"phone": "+974 4444 0199"}, "phone"),
    ],
)
def test_a_file_that_says_something_else_is_not_used(
    tmp_path: Path, name: str, facts: Callable[[], Profile], contact: dict[str, Any], kind: str
) -> None:
    with pytest.raises(LayoutError) as caught:
        open_layout(tmp_path, LAYOUTS[name](), facts(), **contact)
    assert [problem.kind for problem in caught.value.problems] == [kind]
    assert (kind in ("email", "phone")) == (caught.value.problems[0].name == "")


def test_missing_skills_and_certificates_are_named(tmp_path: Path) -> None:
    skill = {"id": "K9", "name": "Cold storage", "aliases": []}
    facts = profile(skills=[*PROFILE["skills"], skill])
    assert open_layout(tmp_path, own_resumes.simple(), facts).not_found == ["Cold storage"]

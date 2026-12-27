"""What changed in a resume: exactly what is different in the Word file (SPEC.md Section 14.4)."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.shared import Pt

from jobhelper.app.documents.changes import (
    MY_PROFILE,
    OLD_VERSION,
    ONLY_IN_PROFILE,
    ResumeChange,
    letter_changes,
    resume_changes,
)
from jobhelper.app.documents.own_layout import OwnLayout
from jobhelper.app.documents.paragraphs import paragraphs_in, text_of
from jobhelper.app.documents.resume import make_resume
from jobhelper.app.services.resume_text import extract_text
from jobhelper.shared.models import (
    ChangeReason,
    CitedText,
    ContactDetails,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.truth import base_resume
from tests.own_resumes import LAYOUTS, saved, simple

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
FIXTURES = Path(__file__).parents[2] / "fixtures"
E1 = "Operations Supervisor at Example Freight Co"
PROFILE = Profile.model_validate_json((FIXTURES / "sample_person" / "profile.json").read_text())
CONTACT = ContactDetails.model_validate_json(
    (FIXTURES / "sample_person" / "contact.json").read_text()
)
ALL = ("E1B1", "E1B2", "E1B3", "E1B4", "E1B5", "E1B6")
OTHER_LISTS = [name for name in LAYOUTS if name != "sentences"]


def with_points(*points: tuple[str, str], job: int = 0) -> TailoredResume:
    """The normal resume, with other points for one job: the text and the fact behind it."""
    resume = base_resume(PROFILE)
    part = TailoredExperience(
        experience_id=resume.experience[job].experience_id,
        bullets=[CitedText(text=text, source_ids=source.split()) for text, source in points],
    )
    jobs = [*resume.experience[:job], part, *resume.experience[job + 1 :]]
    return resume.model_copy(update={"experience": jobs})


def own(*ids: str) -> list[tuple[str, str]]:
    texts = {bullet.id: bullet.text for job in PROFILE.experience for bullet in job.bullets}
    return [(texts[name], name) for name in ids]


def reason(
    text: str, target: str | None = "E1", section: str = "experience", need: str | None = None
) -> ChangeReason:
    return ChangeReason.model_validate(
        {"section": section, "target_id": target, "reason": text, "requirement": need}
    )


def standard(resume: TailoredResume) -> bytes:
    return make_resume(resume, PROFILE, CONTACT, NOW)


def look(resume: TailoredResume, *reasons: ChangeReason, **options: Any) -> list[ResumeChange]:
    """The changes in the layout of Job Helper."""
    before = standard(base_resume(PROFILE))
    return resume_changes(before, standard(resume), PROFILE, resume, list(reasons), **options)


@pytest.fixture(params=LAYOUTS)
def layout(request: pytest.FixtureRequest, tmp_path: Path) -> OwnLayout:
    data = LAYOUTS[request.param]()
    file = tmp_path / "resume.docx"
    file.write_bytes(data)
    return OwnLayout(file, extract_text(file.name, data), PROFILE, CONTACT)


def in_layout(
    layout: OwnLayout, resume: TailoredResume, *reasons: ChangeReason, left_out: Any = ()
) -> list[ResumeChange]:
    data, written = layout.make(resume, NOW, (), left_out)
    return resume_changes(layout.original(), data, PROFILE, written, list(reasons))


def test_dads_own_resume_has_no_changes(layout: OwnLayout) -> None:
    assert look(base_resume(PROFILE)) == []
    assert in_layout(layout, base_resume(PROFILE)) == []


def test_only_the_line_that_moved_is_named() -> None:
    resume = with_points(*own("E1B4", "E1B1", "E1B2", "E1B3", "E1B5", "E1B6"))
    [change] = look(resume, reason("Stock is the main duty", need="Stock records"))
    assert (change.kind, change.what) == ("moved", f"Moved from 4th to 1st place in {E1}")
    assert change.after == ["Led monthly stock counts and followed up differences."]
    assert change.before == []  # The words are the same.
    assert (change.why, change.requirement) == ("Stock is the main duty.", "Stock records")


def test_a_line_that_moved_down_is_named_too() -> None:
    [change] = look(with_points(*own("E1B2", "E1B3", "E1B4", "E1B5", "E1B1", "E1B6")))
    assert change.what == f"Moved from 1st to 5th place in {E1}"
    assert change.after == ["Supervised a team of 18 across two shifts."]


def test_several_lines_that_moved_say_from_where_to_where() -> None:
    [change] = look(with_points(*own("E1B5", "E1B4", "E1B1", "E1B2", "E1B3", "E1B6")))
    assert change.what == f"Moved 2 lines in {E1}"
    assert change.after == [
        "From 5th to 1st place: Gave safety introductions to new warehouse staff.",
        "From 4th to 2nd place: Led monthly stock counts and followed up differences.",
    ]


def test_a_full_stop_or_a_capital_is_not_a_change() -> None:
    assert look(with_points(*[(f"{text.upper()}.", name) for text, name in own(*ALL)])) == []


def test_new_words_show_before_after_and_why() -> None:
    points = [("Led 18 staff across two shifts", "E1B1"), *own(*ALL[1:])]
    [change] = look(with_points(*points), reason("The posting speaks of staff", "E1B1"))
    assert (change.kind, change.what) == ("reworded", f"Reworded a line in {E1}")
    assert change.before == ["Supervised a team of 18 across two shifts."]
    assert change.after == ["Led 18 staff across two shifts."]
    assert change.why == "The posting speaks of staff."


def test_a_line_can_be_new_and_in_another_place() -> None:
    points = [*own("E1B2", "E1B3"), ("Led 18 staff across two shifts", "E1B1"), *own(*ALL[3:])]
    points = [points[2], *points[:2], *points[3:]]
    points.insert(0, points.pop(3))
    first = reason("Stock is asked for", "E1B4")
    [moved, reworded] = look(with_points(*points), first, reason("Order", "E1"))
    assert moved.what == f"Moved from 4th to 1st place in {E1}"
    assert moved.why == "Order."  # The reason for new words is not the reason for a place.
    assert (reworded.kind, reworded.why) == ("reworded", None)


def test_fewer_words_are_called_shorter() -> None:
    points = [*own("E1B1"), ("Reduced late dispatches by 22%", "E1B2"), *own(*ALL[2:])]
    [change] = look(with_points(*points))
    assert (change.kind, change.what) == ("shortened", f"Shortened a line in {E1}")


def test_every_line_that_is_gone_or_new_is_named(layout: OwnLayout) -> None:
    gone = reason('You asked for this: "remove the reports"', "E1B6")
    resume = with_points(*own(*ALL[:5]))
    changes = in_layout(layout, resume, gone, left_out={"E1B6"})
    assert [change.kind for change in changes if change.kind != "gap"] in (
        ["left_out"],
        ["shortened"],  # A file with sentences has all points in one paragraph.
    )
    assert "Prepared weekly performance reports" in " ".join(changes[0].before)
    assert changes[0].why == 'You asked for this: "remove the reports".'


def test_what_an_older_version_left_out_can_be_put_back() -> None:
    changes = look(with_points(*own(*ALL[:4])), is_old=True)
    assert [(c.kind, c.why) for c in changes] == [("left_out", OLD_VERSION)] * 2
    assert [c.before for c in changes] == [
        ["Gave safety introductions to new warehouse staff."],
        ["Prepared weekly performance reports in Microsoft Excel."],
    ]


def test_an_older_reason_goes_to_the_change_that_it_talks_about() -> None:
    text = "Safety introductions moved up because this job gives them to new staff"
    points = [("Led 18 staff across two shifts", "E1B1"), *own("E1B5", *ALL[1:4], "E1B6")]
    changes = look(with_points(*points), reason(text), is_old=True)
    assert [change.why for change in changes] == [None, f"{text}."]


def test_a_reason_for_another_job_is_not_mixed_in() -> None:
    points = own("E1B4", "E1B1", "E1B2", "E1B3", "E1B5", "E1B6")
    [change] = look(with_points(*points), reason("Stock counts matter in this job", "E2"))
    assert change.why is None


def test_skills_headline_and_summary(layout: OwnLayout) -> None:
    base = base_resume(PROFILE)
    resume = base.model_copy(
        update={
            "headline": CitedText(text="Warehouse and fleet supervisor", source_ids=["S1"]),
            "skill_ids": ["K3", "K1", "K2", "K4", "K5"],
            "summary": base.summary[::-1],
        }
    )
    reasons = [
        reason("Warehouse first", None, "headline"),
        reason("Leading people comes first", None, "summary"),
        reason("Team supervision is asked for", None, "skills"),
    ]
    for changes in (look(resume, *reasons), in_layout(layout, resume, *reasons)):
        assert all(change.why for change in changes), changes
        found = {change.what: change for change in changes}
        summary = [c for c in changes if "summary" in c.what]
        assert len(summary) == 1
        if "Changed the line under your name" in found:
            change = found["Changed the line under your name"]
            assert change.before[0].casefold() == PROFILE.headline.casefold()
        if "Changed the order of your skills" in found:
            assert "Team supervision" in found["Changed the order of your skills"].after[0]


def test_every_new_line_of_the_file_is_in_the_list(layout: OwnLayout) -> None:
    """The rule of this step: old lines and changes together explain the whole new file."""
    points = [("Led 18 staff across two shifts", "E1B1"), *own("E1B5", *ALL[1:4], "E1B6")]
    resume = with_points(*points)
    data, written = layout.make(resume, NOW)
    changes = resume_changes(layout.original(), data, PROFILE, written, [])
    old = _file_lines(layout.original())
    shown = " ".join(text for change in changes for text in change.after)
    for line in _file_lines(data):
        assert line in old or line.lstrip("\u2022- \t").rstrip(".") in shown
    assert {change.kind for change in changes} <= {"moved", "reworded", "reordered"}


def _file_lines(data: bytes) -> list[str]:
    body = Document(io.BytesIO(data)).element.body
    return [line for p in paragraphs_in(body) for line in text_of(p).split("\n")]


# --- The look and gaps ---


def edited(change: Callable[[Any], None]) -> list[ResumeChange]:
    before = simple()
    document = Document(io.BytesIO(before))
    change(document)
    return resume_changes(before, saved(document), PROFILE, base_resume(PROFILE), [])


def line_with(document: Any, text: str) -> Any:
    return next(p for p in document.paragraphs if text in p.text)


def test_a_new_empty_line_is_named() -> None:
    [change] = edited(lambda d: line_with(d, "Led monthly").insert_paragraph_before(""))
    assert (change.kind, change.what) == ("gap", f"There is a new empty line in {E1}")
    assert "Planned daily routes" in change.after[0]


def test_another_font_or_size_is_named_once_for_all_lines() -> None:
    def bigger(document: Any) -> None:
        for text in ("Led monthly", "Planned daily"):
            for run in line_with(document, text).runs:
                run.font.size = Pt(15)

    [change] = edited(bigger)
    assert (change.kind, change.what) == ("look", "The look of 2 lines changed")
    assert "size 15" in change.after[0].casefold()


def test_a_lost_bullet_is_named() -> None:
    def plain(document: Any) -> None:
        line_with(document, "Led monthly").style = document.styles["Normal"]

    [change] = edited(plain)
    assert change.kind == "look"
    assert "a bullet" in change.before[0].casefold()
    assert "no bullet" in change.after[0].casefold()


# --- Reasons that code knows ---


def test_words_from_my_profile_are_explained(tmp_path: Path) -> None:
    changed = PROFILE.model_dump(mode="json")
    changed["experience"][0]["bullets"][0]["text"] = "Supervised a team of 20 across two shifts"
    changed["experience"][0]["bullets"].append({"id": "E1B9", "text": "Managed the night shift"})
    profile = Profile.model_validate(changed)
    data = simple()
    file = tmp_path / "resume.docx"
    file.write_bytes(data)
    layout = OwnLayout(file, extract_text(file.name, data), profile, CONTACT)
    made, written = layout.make(base_resume(profile), NOW)
    [reworded, added] = resume_changes(layout.original(), made, profile, written, [])
    assert (reworded.kind, reworded.why) == ("reworded", MY_PROFILE)
    assert (added.kind, added.after, added.why) == (
        "added",
        ["Managed the night shift"],
        ONLY_IN_PROFILE,
    )


def test_a_letter_is_compared_sentence_by_sentence() -> None:
    before = "I lead. I plan.\n\nThank you."
    assert letter_changes(before, before) == []
    [change] = letter_changes(before, "I lead. I count.\n\nThank you.")
    assert (change.kind, change.before, change.after) == ("reworded", ["I plan."], ["I count."])
    [new, gone] = letter_changes(before, "Hello. I lead. I plan.")
    assert (new.kind, new.after, new.before) == ("added", ["Hello."], [])
    assert (gone.kind, gone.after, gone.before) == ("left_out", [], ["Thank you."])


@pytest.mark.parametrize("number", range(1, 9))
def test_the_text_after_a_change_is_in_the_word_file(number: int) -> None:
    """The acceptance rule of this step, for every sample job."""
    result: Any = json.loads((FIXTURES / "sample_jobs" / "result.json").read_text())
    job = result[f"jobs/job_{number:02d}.json"]
    resume = TailoredResume.model_validate(job["resume"])
    reasons = [ChangeReason.model_validate(item) for item in job["change_reasons"]]
    new_text = "\n".join(p.text for p in Document(io.BytesIO(standard(resume))).paragraphs)
    changes = look(resume, *reasons)
    assert changes
    assert not any(change.kind in ("left_out", "look", "gap") for change in changes)
    assert all(change.why for change in changes)
    for change in changes:
        for text in change.after:
            assert text.rpartition(" place: ")[2] in new_text

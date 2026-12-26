"""What changed in a resume (SPEC.md Section 14.4)."""

from __future__ import annotations

import io
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from jobhelper.app.documents.changes import MOST_CHANGES, ResumeChange, resume_changes
from jobhelper.app.documents.resume import make_resume
from jobhelper.shared.models import (
    ChangeReason,
    CitedText,
    ContactDetails,
    Profile,
    TailoredExperience,
    TailoredResume,
    utc_now,
)
from jobhelper.shared.truth import base_resume

TODAY = date(2026, 12, 26)
FIXTURES = Path(__file__).parents[2] / "fixtures"
E1 = "Operations Supervisor at Example Freight Co"


@pytest.fixture
def profile() -> Profile:
    return Profile.model_validate_json((FIXTURES / "sample_person" / "profile.json").read_text())


def with_points(profile: Profile, *points: tuple[str, str], job: int = 0) -> TailoredResume:
    """The normal resume, with other points for one job: the text and the fact behind it."""
    resume = base_resume(profile, TODAY)
    part = TailoredExperience(
        experience_id=resume.experience[job].experience_id,
        bullets=[CitedText(text=text, source_ids=source.split()) for text, source in points],
    )
    jobs = [*resume.experience[:job], part, *resume.experience[job + 1 :]]
    return resume.model_copy(update={"experience": jobs})


def own(profile: Profile, *ids: str) -> list[tuple[str, str]]:
    texts = {bullet.id: bullet.text for job in profile.experience for bullet in job.bullets}
    return [(texts[name], name) for name in ids]


def reason(text: str, section: str = "experience", target: str | None = "E1") -> ChangeReason:
    return ChangeReason.model_validate(
        {"section": section, "target_id": target, "reason": text, "requirement": None}
    )


def look(resume: TailoredResume, profile: Profile, *reasons: ChangeReason) -> list[ResumeChange]:
    return resume_changes(resume, profile, TODAY, list(reasons))


ALL = ("E1B1", "E1B2", "E1B3", "E1B4", "E1B5", "E1B6")


def test_dads_own_resume_has_no_changes(profile: Profile) -> None:
    assert look(base_resume(profile, TODAY), profile) == []


def test_only_the_point_that_moved_up_is_named(profile: Profile) -> None:
    order = ("E1B4", "E1B1", "E1B2", "E1B3", "E1B5", "E1B6")
    [change] = look(with_points(profile, *own(profile, *order)), profile)
    assert (change.kind, change.what) == ("moved_up", f"Moved this to the top of {E1}")
    assert change.after == ["Led monthly stock counts and followed up differences."]
    assert change.before == []  # The words are the same.


def test_a_full_stop_or_a_capital_is_not_a_change(profile: Profile) -> None:
    points = [(f"{text.upper()}.", name) for text, name in own(profile, *ALL)]
    assert look(with_points(profile, *points), profile) == []


def test_new_words_show_before_and_after(profile: Profile) -> None:
    points = [("Led 18 staff across two shifts", "E1B1"), *own(profile, *ALL[1:])]
    [change] = look(with_points(profile, *points), profile)
    assert (change.kind, change.what) == ("reworded", f"Reworded a point in {E1}")
    assert change.before == ["Supervised a team of 18 across two shifts."]
    assert change.after == ["Led 18 staff across two shifts."]


def test_fewer_words_are_called_shorter(profile: Profile) -> None:
    points = [*own(profile, "E1B1"), ("Reduced late dispatches by 22%", "E1B2")]
    points += own(profile, *ALL[2:])
    [change] = look(with_points(profile, *points), profile)
    assert (change.kind, change.what) == ("shortened", f"Shortened a point in {E1}")


def test_two_points_can_become_one(profile: Profile) -> None:
    joined = ("Supervised 18 staff and introduced new staff to safety", "E1B1 E1B5")
    points = [joined, *own(profile, "E1B2", "E1B3", "E1B4", "E1B6")]
    [change] = look(with_points(profile, *points), profile)
    assert change.what == f"Put 2 points together in {E1}"
    assert len(change.before) == 2


def test_points_that_were_left_out_are_shown(profile: Profile) -> None:
    [change] = look(with_points(profile, *own(profile, *ALL[:4])), profile)
    assert (change.kind, change.what) == ("left_out", f"Left out 2 points in {E1}")
    assert change.before == [
        "Gave safety introductions to new warehouse staff.",
        "Prepared weekly performance reports in Microsoft Excel.",
    ]
    assert change.after == []


def test_a_point_that_a_normal_resume_has_no_room_for(profile: Profile) -> None:
    old = profile.experience[2].model_copy(
        update={"bullets": [*profile.experience[2].bullets, *_more_points()]}
    )
    longer = profile.model_copy(update={"experience": [*profile.experience[:2], old]})
    points = own(longer, "E3B1", "E3B2", "E3B4")
    changes = look(with_points(longer, *points, job=2), longer)
    kinds = [(change.kind, change.what) for change in changes]
    place = "Dispatch Assistant at Demo Haulage"
    assert ("highlighted", f"Included one more point from your profile in {place}") in kinds


def _more_points() -> list[Any]:
    from jobhelper.shared.models import Fact

    return [
        Fact(id="E3B3", text="Answered the phone"),
        Fact(id="E3B4", text="Kept the vehicle book up to date"),
    ]


def test_skills_headline_and_certificates(profile: Profile) -> None:
    resume = base_resume(profile, TODAY).model_copy(
        update={
            "headline": CitedText(text="Warehouse supervisor", source_ids=["S1"]),
            "skill_ids": ["K3", "K1"],
            "certification_ids": [],
        }
    )
    changes = look(resume, profile)
    assert [change.what for change in changes] == [
        "Changed the line under your name",
        "Put Team supervision first in your key skills",
        "Left out 3 skills",
        "Left out a certificate",
    ]


def test_a_reason_belongs_to_the_change_that_it_talks_about(profile: Profile) -> None:
    order = ("E1B5", "E1B4", "E1B1", "E1B2", "E1B3", "E1B6")
    text = "Safety introductions moved up because this job gives them to new staff"
    changes = look(with_points(profile, *own(profile, *order)), profile, reason(text))
    assert [change.why for change in changes] == [f"{text}.", None]


def test_a_reason_about_an_unchanged_line_is_not_shown(profile: Profile) -> None:
    """It would look like the reason for another change."""
    points = [("Supervised 18 staff across two shifts", "E1B1"), *own(profile, *ALL[1:])]
    text = "Safety introductions stay in place because this job trains new staff"
    [change] = look(with_points(profile, *points), profile, reason(text))
    assert change.why is None


def test_a_reason_for_another_job_is_not_mixed_in(profile: Profile) -> None:
    points = own(profile, "E1B4", "E1B1", "E1B2", "E1B3", "E1B5", "E1B6")
    text = "Stock counts matter in this job"
    [change] = look(with_points(profile, *points), profile, reason(text, target="E2"))
    assert change.why is None


def test_there_are_at_most_eight_and_the_useful_ones_stay(profile: Profile) -> None:
    resume = with_points(
        profile,
        *[(f"Personally {text[0].lower()}{text[1:]}", name) for text, name in own(profile, *ALL)],
    ).model_copy(
        update={
            "headline": CitedText(text="Warehouse supervisor", source_ids=["S1"]),
            "skill_ids": ["K3"],
            "education_ids": [],
            "certification_ids": [],
            "language_ids": ["L1"],
        }
    )
    changes = look(resume, profile)
    assert len(changes) == MOST_CHANGES
    assert changes[0].what == "Changed the line under your name"


@pytest.mark.parametrize("number", range(1, 9))
def test_the_text_after_a_change_is_in_the_word_file(profile: Profile, number: int) -> None:
    """The acceptance rule of this step, for every sample job."""
    result: Any = json.loads((FIXTURES / "sample_jobs" / "result.json").read_text())
    job = result[f"jobs/job_{number:02d}.json"]
    resume = TailoredResume.model_validate(job["resume"])
    reasons = [ChangeReason.model_validate(item) for item in job["change_reasons"]]
    contact = ContactDetails.model_validate_json(
        (FIXTURES / "sample_person" / "contact.json").read_text()
    )
    now: datetime = utc_now()
    file = io.BytesIO(make_resume(resume, profile, contact, now))
    before = io.BytesIO(make_resume(base_resume(profile, TODAY), profile, contact, now))
    new_text = "\n".join(paragraph.text for paragraph in Document(file).paragraphs)
    old_text = "\n".join(paragraph.text for paragraph in Document(before).paragraphs)
    changes = resume_changes(resume, profile, TODAY, reasons)
    assert changes
    for change in changes:
        for text in change.after:
            assert text in new_text
        if change.kind == "left_out":
            for text in change.before:
                assert text in old_text or text.split(", ")[0] in old_text
                assert text not in new_text

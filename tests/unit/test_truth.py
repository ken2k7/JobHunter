"""Invented claims must be caught by ordinary code (SPEC.md Sections 14.2 and 21.1)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.shared.answers import TailorAnswer
from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.numbers import missing_numbers, numbers_in
from jobhelper.shared.paths import resource_folder
from jobhelper.shared.truth import (
    Line,
    base_resume,
    bullet_limit,
    check_line,
    check_resume,
    lines_of,
    recheck_resume,
    repair_structure,
    use_original,
)

FIXTURES = resource_folder("fixtures")
TODAY = date(2026, 12, 24)


def load(path: str) -> Any:
    return json.loads((FIXTURES / path).read_text(encoding="utf-8"))


PROFILE = Profile.model_validate(load("sample_person/profile.json"))
SPARSE = Profile.model_validate(load("sample_person/profile_sparse.json"))
ANSWERS = {i["match"][0]: i["answer"] for i in load("engine/tailor_resume.json")["saved"]}


def checks(text: str, *sources: str, job: str | None = "E1", line: str = "E1_1") -> set[str]:
    return {p.check for p in check_line(Line(line, text, sources, job), PROFILE)}


# --- Honest changes are allowed ---


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        ("Supervised a team of 18 across two shifts", ["E1B1"]),
        ("Led 18 staff across two shifts.", ["E1B1"]),
        ("Supervised eighteen people across 2 shifts", ["E1B1"]),
        ("Cut late dispatches by 22 percent in one year", ["E1B2"]),
        ("Reduced late departures by 22% in 1 year", ["E1B2"]),
        ("Prepared weekly reports in Excel", ["E1B6"]),
        ("Planned routes for 25 vehicles every day", ["E1B3"]),
        ("Supervised a team of 18 and planned daily routes for 25 vehicles", ["E1B1", "E1B3"]),
        ("Operations Supervisor in Doha since 2019", ["E1"]),
    ],
)
def test_faithful_rewording_is_allowed(text: str, sources: list[str]) -> None:
    assert checks(text, *sources) == set()


def test_all_honest_sample_resumes_pass() -> None:
    for company, answer in ANSWERS.items():
        resume, repairs = repair_structure(
            TailorAnswer.model_validate(answer).resume, PROFILE, TODAY
        )
        found = check_resume(resume, PROFILE)
        if company == "Mock Medical Supplies":
            assert {(p.line, p.check) for p in found} == {
                ("headline", "names"),
                ("E1_2", "names"),
                ("E1_2", "numbers"),
            }
        else:
            assert (found, repairs) == ([], []), company


# --- Invented claims are caught ---


@pytest.mark.parametrize(
    ("text", "sources", "check"),
    [
        # Added skills and tools
        ("Prepared weekly reports in SAP", ["E1B6"], "names"),
        ("Prepared weekly reports in sap", ["E1B6"], "names"),
        ("Prepared weekly reports in Microsoft Excel and Power BI", ["E1B6"], "names"),
        ("SAP stock counts and followed up differences", ["E1B4"], "names"),
        ("Led monthly stock counts with WMS", ["E1B4"], "names"),
        ("Led monthly stock counts using 5S", ["E1B4"], "names"),
        ("Led monthly stock counts in Microsoft Excel", ["E1B4"], "names"),
        ("Gave NEBOSH safety introductions to new warehouse staff", ["E1B5"], "names"),
        ("Gave ISO 45001 safety introductions", ["E1B5"], "names"),
        ("Supervised a team of 18 and handled payroll", ["E1B1"], "strength"),
        ("Planned daily routes and procurement", ["E1B3"], "strength"),
        # Changed numbers
        ("Supervised a team of 80 across two shifts", ["E1B1"], "numbers"),
        ("Supervised a team of 18 across three shifts", ["E1B1"], "numbers"),
        ("Reduced late dispatches by 32% in one year", ["E1B2"], "numbers"),
        ("Reduced late dispatches by 22 in one year", ["E1B2"], "numbers"),
        ("Reduced late dispatches by twenty-five percent", ["E1B2"], "numbers"),
        ("Supervised a team of over 18 across two shifts", ["E1B1"], "numbers"),
        ("Supervised 18+ staff across two shifts", ["E1B1"], "numbers"),
        ("Planned daily routes for 25 vehicles worth QAR 2 million", ["E1B3"], "numbers"),
        ("Operations Supervisor since 2015", ["E1"], "numbers"),
        ("Supervised a team of 2 across 18 shifts", ["E1B1"], "numbers"),
        ("Reduced late dispatches by 22% in one month", ["E1B2"], "numbers"),
        ("Prepared daily performance reports", ["E1B6"], "numbers"),
        ("Planned weekly routes for 25 delivery vehicles", ["E1B3"], "numbers"),
        ("Gave safety introductions in arabic", ["E1B5"], "names"),
        ("Led monthly stock counts for hundreds of products", ["E1B4"], "strength"),
        # Stronger duties
        ("Managed weekly performance reports", ["E1B6"], "strength"),
        ("Increased late dispatches by 22% in one year", ["E1B2"], "strength"),
        ("Designed daily routes for 25 delivery vehicles", ["E1B3"], "strength"),
        ("Planned every route for 25 delivery vehicles", ["E1B3"], "strength"),
        ("Solely planned daily routes for 25 delivery vehicles", ["E1B3"], "strength"),
        ("Improved monthly stock counts", ["E1B4"], "strength"),
        ("Successfully led monthly stock counts", ["E1B4"], "strength"),
        # New titles
        ("Operations manager for a team of 18", ["E1", "E1B1"], "strength"),
        ("Senior supervisor of a team of 18", ["E1", "E1B1"], "strength"),
        ("Certified supervisor of a team of 18", ["E1", "E1B1"], "strength"),
        # Facts from another job, and sources that do not exist
        ("Trained 14 new starters in forklift safety", ["E2B3"], "ownership"),
        ("Supervised a team of 18 with inventory management", ["E1B1", "K1"], "ownership"),
        ("Supervised a team of 18 across two shifts", ["E9B9"], "ids"),
        ("Supervised a team of 18 across two shifts", [], "ids"),
        # Contact details
        ("Supervised a team of 18, call +974 5555 0100", ["E1B1"], "contact"),
        ("Supervised a team of 18, sam@example.com", ["E1B1"], "contact"),
        # Length
        ("Supervised a team of 18 across two shifts " * 8, ["E1B1"], "length"),
    ],
)
def test_invented_claims_are_caught(text: str, sources: list[str], check: str) -> None:
    assert check in checks(text, *sources)


def test_helped_never_becomes_led() -> None:
    for text in ("Led the move of 4,000 pallets", "Moved 4,000 pallets to a new warehouse"):
        assert "strength" in checks(text, "E2B2", job="E2", line="E2_1")
    assert checks("Helped to move 4,000 pallets", "E2B2", job="E2", line="E2_1") == set()


def test_a_true_fact_in_the_wrong_job_is_caught_even_word_for_word() -> None:
    assert "ownership" in checks("Led a team of 9 receiving and storing goods", "E2B1")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Operations supervisor with warehouse experience", set()),
        ("Operations Supervisor With Warehouse Experience", set()),
        ("Operations manager with warehouse experience", {"strength"}),
        ("Operations supervisor with SAP experience", {"names"}),
        ("Award-winning operations supervisor", {"strength"}),
        ("Operations supervisor with 20 years of experience", {"numbers"}),
    ],
)
def test_headlines(text: str, expected: set[str]) -> None:
    assert checks(text, "S1", "E1", job=None, line="headline") == expected


def test_stored_contact_details_are_caught_without_a_pattern() -> None:
    contact = ContactDetails.model_validate(load("sample_person/contact.json"))
    line = Line("summary_1", f"{contact.full_name} has 12 years of work", ("S1",))
    assert "contact" in {p.check for p in check_line(line, PROFILE, contact)}


# --- Numbers ---


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("22%", "twenty-two percent"),
        ("4,000", "four thousand"),
        ("4000", "4 thousand"),
        ("4k", "4,000"),
        ("120", "one hundred and twenty"),
        ("2.5 million", "2,500,000"),
        ("QAR 5,000", "5000 QAR"),
        ("QR 5,000", "five thousand riyals"),
        ("$1,500", "USD 1500"),
        ("over 20", "20+"),
        ("more than twenty", "over 20"),
        ("\u0662\u0665", "25"),
        ("24", "two dozen"),
    ],
)
def test_the_same_number_in_other_words(first: str, second: str) -> None:
    assert numbers_in(first) == numbers_in(second) != set()


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        ("22", "22%"),
        ("QAR 5,000", "USD 5,000"),
        ("over 20", "20"),
        ("20", "nearly 20"),
        ("20 thousand", "20"),
        ("1.5", "15"),
        ("2020", "2019-03 to 2021"),
        ("eighteen", "80"),
    ],
)
def test_different_numbers_are_found(text: str, facts: str) -> None:
    assert missing_numbers(text, facts)


@given(st.integers(min_value=0, max_value=10**9), st.integers(min_value=0, max_value=10**9))
def test_only_equal_whole_numbers_match(first: int, second: int) -> None:
    for shown in (f"{first}", f"{first:,}"):
        assert bool(missing_numbers(f"Moved {shown} boxes", f"Moved {second:,} boxes")) is (
            first != second
        )


@given(st.text(max_size=80))
def test_any_text_can_be_read(text: str) -> None:
    numbers_in(text)
    check_line(Line("E1_1", text or "x", ("E1B1",), "E1"), PROFILE)


@given(st.sampled_from([*PROFILE.experience]), st.integers(min_value=0, max_value=9999))
def test_a_changed_number_never_passes(job: Any, number: int) -> None:
    for bullet in job.bullets:
        known = numbers_in(bullet.text)
        if not any(n.value == number for n in known):
            line = Line(
                f"{job.id}_1", f"{bullet.text} for {number} customers", (bullet.id,), job.id
            )
            assert "numbers" in {p.check for p in check_line(line, PROFILE)}


# --- The whole resume ---


def test_the_base_resume_is_always_true() -> None:
    for profile in (PROFILE, SPARSE):
        resume = base_resume(profile, TODAY)
        assert check_resume(resume, profile) == []
        assert repair_structure(resume, profile, TODAY) == (resume, [])


def test_recent_jobs_have_six_points_and_older_jobs_three() -> None:
    limits = [bullet_limit(job, TODAY) for job in PROFILE.experience]
    assert limits == [6, 3, 3]
    recent = PROFILE.experience[1].model_copy(update={"end": "2021-12"})
    assert bullet_limit(recent, TODAY) == 6
    assert bullet_limit(SPARSE.experience[0], TODAY) == 6


def test_missing_repeated_and_moved_jobs_are_repaired() -> None:
    base = base_resume(PROFILE, TODAY)
    first, second, third = base.experience
    unknown = TailoredExperience(experience_id="E9", bullets=first.bullets)
    broken = base.model_copy(update={"experience": [third, unknown, first]})
    fixed, problems = repair_structure(broken, PROFILE, TODAY)
    assert [job.experience_id for job in fixed.experience] == ["E1", "E2", "E3"]
    assert fixed.experience[1] == second
    assert [p.check for p in problems] == ["history"]


def test_too_many_points_and_unknown_ids_are_removed() -> None:
    base = base_resume(PROFILE, TODAY)
    long = [CitedText(text="Led a team of 9", source_ids=["E2B1"])] * 5
    changed = base.model_copy(
        update={
            "experience": [
                base.experience[0],
                TailoredExperience(experience_id="E2", bullets=long),
                TailoredExperience(experience_id="E3", bullets=[]),
            ],
            "skill_ids": ["K2", "K2", "K77", "C1"],
            "certification_ids": ["C1", "C9"],
        }
    )
    fixed, problems = repair_structure(changed, PROFILE, TODAY)
    assert len(fixed.experience[1].bullets) == 3
    assert len(fixed.experience[2].bullets) == 1
    assert (fixed.skill_ids, fixed.certification_ids) == (["K2"], ["C1"])
    assert {p.check for p in problems} == {"length", "skills"}


def test_failing_lines_become_the_original_words() -> None:
    answer = TailorAnswer.model_validate(ANSWERS["Mock Medical Supplies"]).resume
    resume, _ = repair_structure(answer, PROFILE, TODAY)
    failing = {p.line for p in check_resume(resume, PROFILE)}
    fixed = use_original(resume, PROFILE, failing, TODAY)
    assert check_resume(fixed, PROFILE) == []
    assert fixed.headline.text == PROFILE.headline
    assert fixed.experience[0].bullets[1].text == (
        "Led monthly stock counts and followed up differences"
    )
    # Lines that passed keep their new wording.
    assert fixed.experience[0].bullets[0] == resume.experience[0].bullets[0]
    everything = " ".join(line.text for line in lines_of(fixed))
    assert "SAP" not in everything
    assert "500" not in everything


def test_an_original_fact_is_never_shown_twice() -> None:
    base = base_resume(PROFILE, TODAY)
    bad = CitedText(text="Managed SAP", source_ids=["E1B1"])
    bullets = [base.experience[0].bullets[0], bad]
    changed = base.model_copy(
        update={
            "experience": [
                TailoredExperience(experience_id="E1", bullets=bullets),
                *base.experience[1:],
            ],
            "summary": [CitedText(text="Invented", source_ids=["X1"])],
        }
    )
    fixed = use_original(changed, PROFILE, {"E1_2", "summary_1"}, TODAY)
    assert len(fixed.experience[0].bullets) == 1
    assert [line.text for line in fixed.summary] == [PROFILE.summary_facts[0].text]
    assert check_resume(fixed, PROFILE) == []


# --- The second check, on Dad's laptop ---

SAM = ContactDetails.model_validate(load("sample_person/contact.json"))


def test_the_second_check_keeps_an_honest_resume_as_it_is() -> None:
    files = load("sample_jobs/result.json")
    for name, content in files.items():
        if name.startswith("jobs/"):
            resume = TailoredResume.model_validate(content["resume"])
            assert recheck_resume(resume, PROFILE, SAM, TODAY) == (resume, []), name


def test_the_second_check_puts_back_what_the_worker_missed() -> None:
    honest = base_resume(PROFILE, TODAY)
    first, *others = honest.experience
    bad = honest.model_copy(
        update={
            "summary": [
                CitedText(text="Sam Rivera has 12 years in fleet operations", source_ids=["S1"]),
                honest.summary[1],
            ],
            "experience": [
                first.model_copy(
                    update={
                        "bullets": [
                            CitedText(text="Managed SAP for 90 people", source_ids=["E1B1"]),
                            *first.bullets[1:],
                        ]
                    }
                ),
                others[1],
                others[0],
            ],
            "skill_ids": [*honest.skill_ids, "K99"],
        }
    )
    resume, problems = recheck_resume(bad, PROFILE, SAM, TODAY)
    assert resume == honest
    assert {p.check for p in problems} >= {"contact", "names", "numbers", "history", "skills"}

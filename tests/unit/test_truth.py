"""Invented claims must be caught by ordinary code (SPEC.md Sections 14.2 and 21.1)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.shared.edits import Sheet
from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    Fact,
    OtherSection,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.numbers import missing_numbers, numbers_in
from jobhelper.shared.paths import resource_folder
from jobhelper.shared.truth import (
    Addition,
    Line,
    base_resume,
    check_line,
    check_resume,
    lost_in,
    missing_facts,
    recheck_resume,
    repair_structure,
    use_original,
    with_additions,
)

FIXTURES = resource_folder("fixtures")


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


def test_all_honest_sample_answers_pass() -> None:
    base = Sheet(base_resume(PROFILE), PROFILE)
    for company, answer in ANSWERS.items():
        found = set()
        for edit in answer["lines"]:
            name = edit["line_id"]
            line = Line(name, edit["text"], tuple(edit["source_ids"]), base.job_of(name))
            found |= {(p.line, p.check) for p in check_line(line, PROFILE)}
            if company != "Mock Medical Supplies" and name != "headline":
                assert lost_in(base.lines[name].text, edit["text"], PROFILE) == [], company
        if company == "Mock Medical Supplies":
            assert found == {("headline", "names"), ("E1_4", "names"), ("E1_4", "numbers")}
        else:
            assert found == set(), company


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


def test_the_base_resume_is_always_true_and_has_everything() -> None:
    for profile in (PROFILE, SPARSE):
        resume = base_resume(profile)
        assert check_resume(resume, profile) == []
        assert repair_structure(resume, profile) == (resume, [])
        assert missing_facts(resume, profile) == []
    assert [len(job.bullets) for job in base_resume(PROFILE).experience] == [6, 3, 2]


def test_there_is_no_limit_for_long_resumes() -> None:
    job = PROFILE.experience[2]
    points = [
        job.bullets[0].model_copy(update={"id": f"E3B{n}", "text": f"Did task {n}"})
        for n in range(1, 30)
    ]
    project = OtherSection(
        id="P1", title="Projects", items=[Fact(id=f"P1B{n}", text=f"Project {n}") for n in range(9)]
    )
    long = PROFILE.model_copy(
        update={
            "experience": [*PROFILE.experience[:2], job.model_copy(update={"bullets": points})],
            "other_sections": [project],
        }
    )
    resume = base_resume(long)
    assert len(resume.experience[2].bullets) == 29
    assert len(resume.other_sections[0].lines) == 9
    assert recheck_resume(resume, long, SAM) == (resume, [])


def test_missing_repeated_and_moved_jobs_are_repaired() -> None:
    base = base_resume(PROFILE)
    first, second, third = base.experience
    unknown = TailoredExperience(experience_id="E9", bullets=first.bullets)
    broken = base.model_copy(update={"experience": [third, unknown, first]})
    fixed, problems = repair_structure(broken, PROFILE)
    assert [job.experience_id for job in fixed.experience] == ["E1", "E2", "E3"]
    assert fixed.experience[1] == second
    assert [p.check for p in problems] == ["history", "complete"]


def test_everything_that_is_missing_comes_back_at_its_own_place() -> None:
    base = base_resume(PROFILE)
    one = CitedText(text="Led a team of 9", source_ids=["E2B1"])
    changed = base.model_copy(
        update={
            "summary": [],
            "experience": [
                TailoredExperience(
                    experience_id="E1",
                    bullets=[base.experience[0].bullets[n] for n in (4, 0, 2)],
                ),
                TailoredExperience(experience_id="E2", bullets=[one]),
                TailoredExperience(experience_id="E3", bullets=[]),
            ],
            "skill_ids": ["K2", "K2", "K77", "C1"],
            "certification_ids": ["C9"],
        }
    )
    assert "E1B2" in missing_facts(changed, PROFILE)
    fixed, problems = repair_structure(changed, PROFILE)
    order = [line.source_ids[0] for line in fixed.experience[0].bullets]
    assert order == ["E1B5", "E1B6", "E1B1", "E1B2", "E1B3", "E1B4"]
    assert fixed.experience[1].bullets[0] == one
    assert (len(fixed.experience[1].bullets), len(fixed.experience[2].bullets)) == (3, 2)
    assert fixed.summary == base.summary
    assert (fixed.skill_ids[0], sorted(fixed.skill_ids)) == ("K2", sorted(base.skill_ids))
    assert fixed.certification_ids == ["C1"]
    assert {p.check for p in problems} == {"complete", "skills"}


def test_only_what_dad_wanted_out_may_be_missing() -> None:
    base = base_resume(PROFILE)
    first = base.experience[0]
    fewer = first.model_copy(update={"bullets": first.bullets[2:]})
    changed = base.model_copy(update={"experience": [fewer, *base.experience[1:]]})
    fixed, _ = repair_structure(changed, PROFILE, {"E1B1"})
    assert fixed.experience[0].bullets[0].source_ids == ["E1B2"]
    assert missing_facts(fixed, PROFILE) == ["E1B1"]


def test_points_that_an_older_version_put_together_come_apart_again() -> None:
    base = base_resume(PROFILE)
    first = base.experience[0]
    together = CitedText(
        text="Supervised a team of 18 and planned daily routes", source_ids=["E1B1", "E1B3"]
    )
    old = first.model_copy(update={"bullets": [together, first.bullets[1]]})
    changed = base.model_copy(update={"experience": [old, *base.experience[1:]]})
    fixed, _ = repair_structure(changed, PROFILE)
    assert fixed.experience[0] == first


def test_failing_lines_become_the_original_words() -> None:
    base = base_resume(PROFILE)
    first = base.experience[0]
    good = CitedText(text="Led 18 staff across two shifts", source_ids=["E1B1"])
    bad = CitedText(text="Managed stock records in SAP for 500 staff", source_ids=["E1B4"])
    extra = CitedText(text="Invented", source_ids=["X1"])
    bullets = [bad, good, *first.bullets[1:3], *first.bullets[4:]]
    changed = base.model_copy(
        update={
            "headline": CitedText(text="SAP supervisor", source_ids=["S1"]),
            "summary": [extra, *base.summary],
            "experience": [
                TailoredExperience(experience_id="E1", bullets=bullets),
                *base.experience[1:],
            ],
        }
    )
    failing = {p.line for p in check_resume(changed, PROFILE)}
    assert failing == {"headline", "summary_1", "E1_1"}
    fixed = use_original(changed, PROFILE, failing)
    assert check_resume(fixed, PROFILE) == []
    assert fixed.headline.text == PROFILE.headline
    assert fixed.summary == base.summary
    # The place stays, and lines that passed keep their new wording.
    assert fixed.experience[0].bullets[:2] == [first.bullets[3], good]


# --- What a new wording leaves out ---


@pytest.mark.parametrize(
    ("before", "after", "lost"),
    [
        ("Supervised a team of 18 across two shifts", "Led 18 staff across two shifts", False),
        ("Supervised a team of 18 across two shifts", "Supervised a team across two shifts", True),
        ("Prepared weekly reports in Microsoft Excel", "Prepared weekly reports", True),
        ("Built the Falcon stock tool in Python for 9 sites", "Built a tool for 9 sites", True),
        (
            "Trained new staff, checked papers, planned routes and followed up late orders",
            "Trained new staff",
            True,
        ),
    ],
)
def test_a_new_wording_may_not_leave_things_out(before: str, after: str, lost: bool) -> None:
    assert bool(lost_in(before, after, PROFILE)) is lost


def test_a_long_line_may_stay_long() -> None:
    long = "Supervised a team of 18 across two shifts, " + "checked papers and routes, " * 10
    job = PROFILE.experience[0]
    fact = job.bullets[0].model_copy(update={"text": long})
    profile = PROFILE.model_copy(
        update={
            "experience": [
                job.model_copy(update={"bullets": [fact, *job.bullets[1:]]}),
                *PROFILE.experience[1:],
            ]
        }
    )
    assert len(long) > 240
    line = Line("E1_1", long.replace("Supervised", "Led"), ("E1B1",), "E1")
    assert "length" not in {p.check for p in check_line(line, profile)}
    much_longer = Line("E1_1", long + long, ("E1B1",), "E1")
    assert "length" in {p.check for p in check_line(much_longer, profile)}


def test_what_dad_adds_counts_only_for_its_own_place() -> None:
    addition = Addition(id="N1", place="E1", text="I also used SAP for the stock counts")
    known = with_additions(PROFILE, [addition])
    line = Line("E1_7", "Used SAP for the stock counts", ("N1",), "E1")
    assert check_line(line, known) == []
    assert {p.check for p in check_line(line, PROFILE)} >= {"ids"}
    other = Line("E2_4", "Used SAP for the stock counts", ("N1",), "E2")
    assert "ownership" in {p.check for p in check_line(other, known)}


# --- The second check, on Dad's laptop ---

SAM = ContactDetails.model_validate(load("sample_person/contact.json"))


def test_the_second_check_keeps_an_honest_resume_as_it_is() -> None:
    files = load("sample_jobs/result.json")
    for name, content in files.items():
        if name.startswith("jobs/"):
            resume = TailoredResume.model_validate(content["resume"])
            assert recheck_resume(resume, PROFILE, SAM) == (resume, []), name


def test_the_second_check_puts_back_what_the_worker_missed() -> None:
    honest = base_resume(PROFILE)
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
    resume, problems = recheck_resume(bad, PROFILE, SAM)
    assert resume == honest
    assert {p.check for p in problems} >= {"contact", "names", "numbers", "history", "skills"}

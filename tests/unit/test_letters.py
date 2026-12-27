"""Cover letters may only say what is true, and must be ready to send (SPEC.md Section 14.6)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import BaseModel

from jobhelper.shared.answers import FixLinesAnswer, VerifyAnswer
from jobhelper.shared.letters import GREETING, Letters, letter_text
from jobhelper.shared.models import ContactDetails, CoverLetter, Profile
from jobhelper.shared.paths import resource_folder
from jobhelper.shared.truth import Line, base_resume

FIXTURES = resource_folder("fixtures")


def load(path: str) -> Any:
    return json.loads((FIXTURES / path).read_text(encoding="utf-8"))


PROFILE = Profile.model_validate(load("sample_person/profile.json"))
SAM = ContactDetails.model_validate(load("sample_person/contact.json"))
POSTING = "We need a manager for 60 people with SAP and five years of experience. Ask Ms Example."
RULES = Letters(
    PROFILE,
    "Warehouse Manager",
    "Sample Stores",
    "Doha, Qatar",
    POSTING,
    "Residence permit for Qatar",
    ["Please say that I can start in January and that I speak Hindi"],
    SAM,
)
OPENING = ("I am writing to apply for the Warehouse Manager position at Sample Stores.", "JOB")
LED = ("I supervised a team of 18 across two shifts.", "E1B1")
CUT = ("In one year I reduced late dispatches by 22%.", "E1B2")
CLOSING = ("I would welcome the chance to discuss this with you.", "JOB")


def problem(text: str, *sources: str) -> str:
    return RULES.problem(Line("L1_1", text, sources))


def letter(*paragraphs: list[tuple[str, str]], greeting: str = GREETING) -> CoverLetter:
    return CoverLetter.model_validate(
        {
            "greeting": greeting,
            "paragraphs": [
                [{"text": text, "source_ids": ids.split()} for text, ids in part]
                for part in paragraphs
            ],
        }
    )


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        OPENING,
        LED,
        CUT,
        CLOSING,
        ("Your posting asks for SAP and five years of experience.", "JOB"),
        ("My experience of supervising 18 people fits the Warehouse Manager role.", "JOB E1B1"),
        ("I hold a residence permit for Qatar.", "WORK"),
        ("I can start in January.", "HIM"),
        ("I speak Hindi.", "HIM"),
        ("Thank you for reading my application.", "JOB"),
        ("I have attached my resume and look forward to hearing from you.", "JOB"),
    ],
)
def test_true_and_polite_sentences_pass(text: str, sources: str) -> None:
    assert problem(text, *sources.split()) == ""


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        # What the posting asks for says nothing about Dad.
        ("I have five years of experience with SAP.", "JOB"),
        ("I have worked with SAP for many years.", "JOB E1B1"),
        ("I managed 60 people.", "JOB E1B1"),
        ("I am a hard worker.", "JOB"),
        ("I supervised a team of 80 across two shifts.", "E1B1"),
        ("I supervised a team of 18.", "E9B9"),
        ("I can start in March.", "HIM"),
        # Nobody should have to fill in anything.
        ("I am writing to [Company name] about this job.", "JOB"),
        ("I am available from XX.", "JOB"),
        ("You can reach me at sam.rivera@example.com.", "JOB"),
        ("I, Sam Rivera, supervised a team of 18.", "E1B1"),
    ],
)
def test_other_sentences_do_not(text: str, sources: str) -> None:
    assert problem(text, *sources.split())


def test_a_name_in_the_greeting_must_be_in_the_posting() -> None:
    assert RULES.greeting("Dear Ms Example,") == "Dear Ms Example,"
    assert RULES.greeting("Dear Sample Stores team") == "Dear Sample Stores team,"
    assert RULES.greeting("Dear Mr Smith,") == GREETING
    assert RULES.greeting("Dear [Name],") == GREETING
    assert RULES.greeting("Hi there,") == GREETING


class Checker:
    """The AI that checks. It refuses sentences with one of these words."""

    def __init__(self, *refuse: str, fix: str = "") -> None:
        self.refuse = refuse
        self.fix = fix
        self.asked: list[str] = []

    async def __call__[ModelT: BaseModel](
        self, task: str, model: type[ModelT], **data: Any
    ) -> ModelT | None:
        self.asked.append(task)
        if model is FixLinesAnswer:
            lines = [
                {"sentence_id": s["sentence_id"], "text": self.fix, "source_ids": ["E1B1"]}
                for s in data["failing_sentences"]
                if self.fix
            ]
            return model.model_validate({"lines": lines})
        assert model is VerifyAnswer
        checks = [
            {
                "sentence_id": s["sentence_id"],
                "result": "unsupported"
                if any(word in s["text"] for word in self.refuse)
                else "supported",
                "explanation": "",
            }
            for s in data["sentences"]
        ]
        return model.model_validate({"checks": checks})


async def test_a_good_letter_stays_as_it_is() -> None:
    good = letter([OPENING], [LED, CUT], [CLOSING])
    ask = Checker()
    assert await RULES.checked(ask, good) == good
    assert ask.asked == ["verify_letter"]


async def test_untrue_sentences_are_fixed_once_or_left_out() -> None:
    bad = letter([OPENING], [("I managed 60 people in SAP.", "E1B1"), LED, CUT], [CLOSING])
    fixed = await RULES.checked(Checker(fix="I led a team of 18."), bad)
    assert fixed is not None
    assert "I led a team of 18. I supervised" in letter_text(fixed)
    shorter = await RULES.checked(Checker(), bad)
    assert shorter == letter([OPENING], [LED, CUT], [CLOSING])
    # The AI can refuse what code allows.
    assert await RULES.checked(Checker("18", "22"), bad) is None


async def test_the_opening_and_the_end_are_always_there() -> None:
    made = await RULES.checked(Checker(), letter([LED, CUT]))
    assert made is not None
    text = letter_text(made)
    assert text.startswith(
        f"{GREETING}\n\nI am writing to apply for the position of Warehouse Manager at Sample "
        "Stores in Doha, Qatar."
    )
    assert text.endswith("talk with you about this position.")


async def test_only_new_sentences_are_checked_after_a_change() -> None:
    old = letter([OPENING], [LED, CUT], [CLOSING])
    new = letter([OPENING], [LED, CUT, ("I can start in January.", "HIM")], [CLOSING])
    ask = Checker("18", "22")  # Would refuse the old ones.
    assert await RULES.checked(ask, new, old) == new


def test_the_laptop_knows_the_contact_details() -> None:
    with_name = letter([OPENING], [LED, CUT, ("Sam Rivera supervised a team.", "E1B1")], [CLOSING])
    assert RULES.rechecked(with_name) == letter([OPENING], [LED, CUT], [CLOSING])
    empty = base_resume(PROFILE)
    assert empty.headline.text

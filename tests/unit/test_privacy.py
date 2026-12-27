from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from jobhelper.shared import logging as safe_logging
from jobhelper.shared.models import ContactDetails, Preferences, Profile
from jobhelper.shared.privacy import (
    PrivacyError,
    assert_safe_to_send,
    detect_contact_details,
    redact,
    restore_placeholders,
)

PERSON = Path(__file__).resolve().parents[2] / "fixtures" / "sample_person"


def load(name: str) -> Any:
    return json.loads((PERSON / f"{name}.json").read_text(encoding="utf-8"))


SAM = ContactDetails.model_validate(load("contact"))

PLANTED = [
    ("Sam Rivera", "name"),
    ("SAM  RIVERA", "name"),
    ("Rivera, Sam", "name"),
    ("sam-rivera", "name"),
    ("Sám Rivera", "name"),
    ("S. Rivera", "name"),
    ("sam.rivera@example.com", "email"),
    ("Sam.Rivera@EXAMPLE.com", "email"),
    ("sam.rivera [at] example [dot] com", "email"),
    ("other.person@example.org", "email"),
    ("+974 5555 0100", "phone"),
    ("0097455550100", "phone"),
    ("5555-0100", "phone"),
    ("(+974) 55 55 01 00", "phone"),
    ("+974\u00a05555\u00a00100", "phone"),
    ("٥٥٥٥٠١٠٠", "phone"),
    ("+44 20 7946 0958", "phone"),
    ("Villa 12, Sample Street 345, Doha", "address"),
    ("sample street 345", "address"),
    ("linkedin.example.com/in/sam-rivera-sample", "link"),
]


@pytest.mark.parametrize(("planted", "kind"), PLANTED)
def test_planted_details_are_blocked_and_the_value_is_not_repeated(planted: str, kind: str) -> None:
    profile = load("profile")
    profile["experience"][0]["bullets"][1]["text"] = f"Reduced delays ({planted}) in one year"
    with pytest.raises(PrivacyError) as caught:
        assert_safe_to_send({"profile": profile}, SAM)
    problems = [(p.field, p.kind) for p in caught.value.problems]
    assert ("profile.experience[0].bullets[1].text", kind) in problems
    assert planted not in str(caught.value)


@pytest.mark.parametrize(("planted", "kind"), PLANTED)
def test_redacted_text_is_safe_to_send(planted: str, kind: str) -> None:
    cleaned = redact(f"Before {planted} after", SAM)
    assert planted not in cleaned
    assert cleaned.startswith("Before [")
    assert cleaned.endswith("] after")
    assert_safe_to_send({"text": cleaned}, SAM)


def test_the_sample_request_is_safe() -> None:
    content = {
        "profile": Profile.model_validate(load("profile")),
        "preferences": Preferences.model_validate(load("preferences")),
        "employers": load("employers"),
        "known_jobs": [
            {
                "fingerprint": "12345678901234567890" * 3 + "abcd",
                "canonical_url": "https://example.com/jobs/1234567890",
            }
        ],
    }
    assert_safe_to_send(content, SAM)


@pytest.mark.parametrize(
    "text",
    [
        "Worked there 2019-2021 and 2014 - 2016",
        "Started 2019-03-01, ended 2021-05-31",
        "Moved 4,000 pallets and saved 1,200,000 QAR",
        "Reduced late dispatches by 22% in one year",
        "Sample sales grew in Rivera Park",
        "Doha, Qatar",
        "ISO 9001:2015 and OSHA 30",
    ],
)
def test_normal_work_history_is_not_blocked(text: str) -> None:
    assert_safe_to_send({"text": text}, SAM)
    assert redact(text, SAM) == text


def test_employer_contact_details_in_a_posting_are_allowed() -> None:
    chat = {
        "posting": {"text": "Call +974 4400 0000 or write to jobs@company.example.com"},
        "question": "Who do I call?",
    }
    assert_safe_to_send(chat, SAM, employer_fields=["posting"])
    with pytest.raises(PrivacyError):
        assert_safe_to_send(chat, SAM)
    chat["question"] = chat["posting"]["text"]  # type: ignore[index]
    with pytest.raises(PrivacyError) as caught:
        assert_safe_to_send(chat, SAM, employer_fields=["posting"])
    assert {p.field for p in caught.value.problems} == {"question"}


def test_stored_details_are_blocked_even_inside_a_posting() -> None:
    with pytest.raises(PrivacyError):
        assert_safe_to_send({"posting": "Dear Sam Rivera"}, SAM, employer_fields=["posting"])


def test_similar_field_names_are_not_treated_as_employer_text() -> None:
    with pytest.raises(PrivacyError):
        assert_safe_to_send({"posting_notes": "a@b.example"}, SAM, employer_fields=["posting"])


def test_field_names_are_checked_too() -> None:
    with pytest.raises(PrivacyError):
        assert_safe_to_send({"answers": {"sam.rivera@example.com": "yes"}}, SAM)


def test_patterns_are_found_before_contact_details_are_known() -> None:
    with pytest.raises(PrivacyError):
        assert_safe_to_send({"text": "write to me@example.org"}, None)


@given(st.text(max_size=60), st.text(max_size=60))
def test_the_stored_email_never_survives_redaction(before: str, after: str) -> None:
    cleaned = redact(f"{before} sam.rivera@example.com {after}", SAM)
    assert "sam.rivera@example.com" not in cleaned
    assert_safe_to_send({"text": cleaned}, SAM)


def test_placeholders_are_restored_only_from_stored_details() -> None:
    text = "Write [NAME], [EMAIL] and [PHONE]"
    assert restore_placeholders(text, SAM) == (
        "Write Sam Rivera, sam.rivera@example.com and +974 5555 0100"
    )
    bare = ContactDetails(full_name="Sam Rivera")
    assert restore_placeholders(text, bare) == "Write Sam Rivera, [EMAIL] and [PHONE]"


def test_details_are_detected_in_a_resume() -> None:
    text = (
        "Sam Rivera\nsam.rivera@example.com | +974 5555 0100\n"
        "Villa 12, Sample Street 345, Doha\n"
        "https://www.linkedin.example.com/in/sam-rivera-sample\nOperations supervisor\n"
    )
    found = detect_contact_details(text)
    assert found == SAM.model_copy(update={"city_country": None})
    assert_safe_to_send({"text": redact(text, found)}, SAM)


def test_the_name_is_found_beside_a_column_with_skills() -> None:
    top = "SKILLS\n- Inventory management\nRoute planning\nLANGUAGES\nEnglish\n"
    found = detect_contact_details(f"{top}Sam Rivera\nOperations supervisor\n{SAM.email}\n")
    assert found.full_name == "Sam Rivera"
    # Without a hint in the address, the first lines count, but never a point of a list.
    other = detect_contact_details("- Route planning\nSam Rivera\nfleet77@example.com\n")
    assert other.full_name == "Sam Rivera"


@pytest.fixture
def log_file(tmp_path: Path) -> Iterator[Path]:
    logger = safe_logging.configure_logging(tmp_path, "app.log")
    safe_logging.set_private_details(SAM)
    yield tmp_path / "app.log"
    safe_logging.set_private_details(None)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.mark.parametrize("planted", [p for p, _ in PLANTED])
def test_planted_details_never_reach_the_log(log_file: Path, planted: str) -> None:
    logging.getLogger("jobhelper.anything").warning("Unexpected value %s", planted)
    safe_logging.log_event("import_failed", detail=planted, count=3)
    try:
        raise ValueError(f"Bad value: {planted}")
    except ValueError as error:
        safe_logging.log_event("import_failed", error=error)
    text = log_file.read_text(encoding="utf-8")
    assert planted not in text
    assert "import_failed" in text
    assert "count=3" in text
    assert "ValueError at" in text


def test_validation_errors_do_not_quote_private_text(log_file: Path) -> None:
    try:
        Preferences.model_validate({"target_roles": "a private sentence from a resume"})
    except ValidationError as error:
        safe_logging.log_event("bad_preferences", error=error)
    assert "private sentence" not in log_file.read_text(encoding="utf-8")


def test_logs_rotate_at_two_megabytes_and_keep_five(tmp_path: Path) -> None:
    logger = safe_logging.configure_logging(tmp_path, "app.log")
    [handler] = logger.handlers
    assert isinstance(handler, logging.handlers.RotatingFileHandler)
    assert (handler.maxBytes, handler.backupCount + 1) == (2_000_000, 5)
    logger.removeHandler(handler)
    handler.close()

"""Looks at what Dad typed before it is sent (SPEC.md Sections 18.3 and 19.2)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import pairwise
from typing import Literal

from jobhelper.shared.models import ContactDetails
from jobhelper.shared.privacy import PLACEHOLDERS, find_contact_details, restore_placeholders

Secret = Literal["password", "card", "id_number"]

_NUMBER = re.compile(r"(?<![\w.])\d(?:[ -]?\d){9,18}(?![\w%])")
_LABELLED_ID = re.compile(
    r"\b(?:qid|qatar id|national id|id (?:number|no)|passport(?: number| no)?|aadhaar|aadhar|"
    r"iqama|emirates id|social security(?: number)?|ssn)\b"
    r"[\s.:#=-]*(?:is\s+)?(?=[a-z0-9-]*\d)[a-z0-9-]{6,}",
    re.IGNORECASE,
)
# "My password is ..." and "code: 1234", but not "I forgot my password" or "the password field".
_PASSWORD = re.compile(
    r"\b(?:password|passcode|pass word|pwd|pin|otp|one[- ]time code|verification code)\b"
    r"(?:\s*[:=]\s*|\s+is\s*:?\s+)(?!(?:not|wrong|too|required|asked|needed|missing|a|the|for|it)\b)"
    r"\S{3,}",
    re.IGNORECASE,
)


def _is_card(digits: str) -> bool:
    """The check that every payment card number passes."""
    if not 13 <= len(digits) <= 19:
        return False
    doubled = [int(d) * (2 if n % 2 else 1) for n, d in enumerate(reversed(digits))]
    return sum(value - 9 if value > 9 else value for value in doubled) % 10 == 0


def _is_national_id(written: str, digits: str) -> bool:
    # Qatar: 11 digits that start with the century. India: 12 digits, written in fours.
    return (len(digits) == 11 and digits[0] in "23") or bool(
        re.fullmatch(r"\d{4}[ -]\d{4}[ -]\d{4}", written)
    )


def find_secrets(text: str) -> list[Secret]:
    """Kinds of text that Dad should look at again. The text itself is never returned."""
    found: list[Secret] = []
    if _PASSWORD.search(text):
        found.append("password")
    numbers = [(m[0], re.sub(r"\D", "", m[0])) for m in _NUMBER.finditer(text)]
    if any(_is_card(digits) for _, digits in numbers):
        found.append("card")
    if _LABELLED_ID.search(text) or any(_is_national_id(*number) for number in numbers):
        found.append("id_number")
    return found


_SOMEONE = {"email": "(an email address)", "phone": "(a phone number)"}


def hide_contact_details(text: str, contact: ContactDetails | None) -> str:
    """Dad's own details become placeholders, which are filled in again on his screen.

    An address or number of somebody else, like a recruiter in a note, gets other words.
    Otherwise the answer would show Dad's own number in its place.
    """
    for known in (True, False):
        pieces, position = [], 0
        for kind, (start, end) in find_contact_details(
            text, contact if known else None, patterns=not known
        ):
            pieces += [text[position:start], PLACEHOLDERS[kind] if known else _SOMEONE[kind]]
            position = end
        text = "".join([*pieces, text[position:]])
    return text


class Restorer:
    """Fills in the placeholders while an answer arrives in pieces."""

    def __init__(self, contact: ContactDetails | None) -> None:
        self._contact = contact
        self._waiting = ""

    def add(self, piece: str) -> str:
        text = self._waiting + piece
        start = text.rfind("[")
        rest = text[start:] if start >= 0 else ""
        is_part = bool(rest) and any(p.startswith(rest) for p in PLACEHOLDERS.values())
        self._waiting = rest if is_part and rest not in PLACEHOLDERS.values() else ""
        return self._restored(text.removesuffix(self._waiting) if self._waiting else text)

    def end(self) -> str:
        rest, self._waiting = self._waiting, ""
        return rest

    def _restored(self, text: str) -> str:
        return restore_placeholders(text, self._contact) if self._contact else text


# --- Long postings ------------------------------------------------------------------------

_IMPORTANT = re.compile(
    r"require|qualif|must\b|need|experience|skill|licen[cs]e|certificat|dut(?:y|ies)|respons|"
    r"you will|apply|applic|send|submit|deadline|clos(?:es|ing)|document|interview|visa|salary",
    re.IGNORECASE,
)
SHORTENED = "(This posting was shortened. Some parts are left out.)"


def _paragraphs(text: str) -> Iterator[str]:
    for paragraph in re.split(r"\n\s*\n", text):
        yield from (paragraph[n : n + 1500] for n in range(0, len(paragraph), 1500))


def shorten_posting(text: str, room: int) -> str:
    """Keeps requirements, duties and how to apply first. The order stays the same."""
    if len(text) <= room:
        return text
    parts = list(_paragraphs(text))
    # A heading is short, so its own words say little about the text below it.
    follows = {n + 1 for n, (part, _) in enumerate(pairwise(parts)) if len(part) < 80}
    important = [
        bool(_IMPORTANT.search(part)) or (n in follows and bool(_IMPORTANT.search(parts[n - 1])))
        for n, part in enumerate(parts)
    ]
    left = room - len(SHORTENED) - 2
    chosen = set()
    for wanted in (True, False):
        for number, part in enumerate(parts):
            if important[number] is wanted and len(part) + 2 <= left:
                chosen.add(number)
                left -= len(part) + 2
    kept = [part for number, part in enumerate(parts) if number in chosen]
    return "\n\n".join([*kept, SHORTENED])

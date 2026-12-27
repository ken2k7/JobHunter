"""Keeps contact details on Dad's laptop (SPEC.md Sections 14.1 and 19.2).

``redact`` replaces contact details with placeholders. ``assert_safe_to_send`` is the last
check before anything leaves the laptop. Problems name the field, never the value.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from jobhelper.shared.models import ContactDetails

Kind = Literal["name", "email", "phone", "address", "link"]
Span = tuple[int, int]

PLACEHOLDERS: dict[Kind, str] = {
    "name": "[NAME]",
    "email": "[EMAIL]",
    "phone": "[PHONE]",
    "address": "[ADDRESS]",
    "link": "[LINK]",
}

_AT = r"(?:@|\uFF20|\s?[\[(]\s?at\s?[\])]\s?)"
_DOT = r"(?:\.|\s?[\[(]\s?dot\s?[\])]\s?)"
_EMAIL = re.compile(rf"[\w.+'-]+{_AT}[\w-]+(?:{_DOT}[\w-]+)+", re.IGNORECASE)
_PHONE = re.compile(r"(?<![\w.,])(?:\+\s?|\(\+?)?\d[\d\s().\-/\u2010-\u2015]{5,}\d(?![\w%])")
_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
_YEAR = re.compile(r"^(?:19|20)\d\d$")


@dataclass(frozen=True)
class PrivacyProblem:
    field: str
    kind: Kind


class PrivacyError(Exception):
    """Something that must stay on this laptop was about to be sent."""

    def __init__(self, problems: list[PrivacyProblem]) -> None:
        self.problems = problems
        listed = ", ".join(f"{p.field} ({p.kind})" for p in problems)
        super().__init__(f"Contact details found in: {listed}")


# --- Matching that ignores case, accents, spacing and punctuation -------------------------


def _fold(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, plus where each one came from in ``text``."""
    letters: list[str] = []
    positions: list[int] = []
    for index, original in enumerate(text):
        for char in unicodedata.normalize("NFKD", original).casefold():
            digit = unicodedata.digit(char, None)
            if digit is not None:
                char = str(digit)
            if char.isalnum():
                letters.append(char)
                positions.append(index)
    return "".join(letters), positions


def _find_folded(text: str, folded: str, positions: list[int], needle: str) -> Iterator[Span]:
    """Whole-word matches of an already folded needle."""
    start = folded.find(needle) if needle else -1
    while start != -1:
        first, last = positions[start], positions[start + len(needle) - 1]
        before = text[first - 1] if first else " "
        after = text[last + 1] if last + 1 < len(text) else " "
        if not (before.isalnum() or after.isalnum()):
            yield first, last + 1
        start = folded.find(needle, start + 1)


def _name_needles(name: str) -> set[str]:
    words = [w for w in (_fold(part)[0] for part in re.split(r"[\s,]+", name)) if w]
    if not words:
        return set()
    if len(words) == 1:
        return {words[0]} if len(words[0]) >= 4 else set()
    first, last = words[0], words[-1]
    found = {"".join(words), first + last, last + first, last + "".join(words[:-1])}
    if len(last) >= 4:
        found.add(first[0] + last)
    return found


def _link_needle(link: str) -> str:
    bare = re.sub(r"^\s*(?:https?://)?(?:www\.)?", "", link, flags=re.IGNORECASE)
    return _fold(re.split(r"[?#]", bare)[0])[0]


def _address_needles(address: str) -> set[str]:
    parts = [_fold(part)[0] for part in re.split(r"[,;\n]", address)]
    specific = {p for p in parts if len(p) >= 6 and any(c.isdigit() for c in p)}
    whole = "".join(parts)
    return specific | ({whole} if len(whole) >= 6 else set())


def _needles(contact: ContactDetails) -> list[tuple[Kind, str]]:
    found: list[tuple[Kind, str]] = []
    if contact.email:
        found.append(("email", _fold(contact.email)[0]))
    for link in filter(None, [contact.linkedin_url, *contact.other_links]):
        found.append(("link", _link_needle(link)))
    if contact.address:
        found += [("address", needle) for needle in _address_needles(contact.address)]
    found += [("name", needle) for needle in _name_needles(contact.full_name)]
    return sorted(found, key=lambda item: -len(item[1]))


def _digits(text: str) -> str:
    return "".join(c for c in _fold(text)[0] if c.isdigit())


def _stored_phone_spans(text: str, phone: str) -> Iterator[Span]:
    """Finds the number with or without its country code and with any separators."""
    wanted = _digits(phone)
    if len(wanted) < 6:
        return
    core = wanted[-8:]
    separator = r"[\s().\-/\u2010-\u2015]*"
    pattern = rf"(?<!\d)(?:\+?[\d\s().\-/]{{0,8}})?{separator.join(core)}(?!\d)"
    plain = "".join(
        str(unicodedata.digit(c)) if unicodedata.digit(c, None) is not None else c for c in text
    )
    for match in re.finditer(pattern, plain):
        skipped = len(match[0]) - len(match[0].lstrip())
        yield match.start() + skipped, match.end()


def _looks_like_dates(candidate: str) -> bool:
    parts = re.findall(r"\d+", candidate)
    return any(_YEAR.match(p) for p in parts) and all(
        _YEAR.match(p) or (len(p) <= 2 and 1 <= int(p) <= 31) for p in parts
    )


def _phone_pattern_spans(text: str) -> Iterator[Span]:
    links = [m.span() for m in _URL.finditer(text)]
    for match in _PHONE.finditer(text):
        count = sum(c.isdigit() for c in match[0])
        inside_link = any(start <= match.start() < end for start, end in links)
        if 8 <= count <= 15 and not inside_link and not _looks_like_dates(match[0]):
            yield match.span()


def find_contact_details(
    text: str, contact: ContactDetails | None, *, patterns: bool = True
) -> list[tuple[Kind, Span]]:
    """Every place in ``text`` that shows a contact detail, without overlaps."""
    found: list[tuple[Kind, Span]] = []
    if contact is not None:
        folded, positions = _fold(text)
        for kind, needle in _needles(contact):
            found += [(kind, s) for s in _find_folded(text, folded, positions, needle)]
        if contact.phone:
            found += [("phone", s) for s in _stored_phone_spans(text, contact.phone)]
    if patterns:
        found += [("email", m.span()) for m in _EMAIL.finditer(text)]
        found += [("phone", s) for s in _phone_pattern_spans(text)]
    # Prefer the longest match when two overlap, so an email is not cut by a name inside it.
    chosen: list[tuple[Kind, Span]] = []
    for kind, (start, end) in sorted(found, key=lambda f: (f[1][0] - f[1][1], f[1][0])):
        if all(end <= s or start >= e for _, (s, e) in chosen):
            chosen.append((kind, (start, end)))
    return sorted(chosen, key=lambda f: f[1][0])


def redact(text: str, contact: ContactDetails | None) -> str:
    """Replace contact details, and anything that looks like one, with placeholders."""
    pieces: list[str] = []
    position = 0
    for kind, (start, end) in find_contact_details(text, contact):
        pieces += [text[position:start], PLACEHOLDERS[kind]]
        position = end
    return "".join([*pieces, text[position:]])


def restore_placeholders(text: str, contact: ContactDetails) -> str:
    """Put Dad's details back, only for showing on his own screen."""
    values: dict[Kind, str | None] = {
        "name": contact.full_name,
        "email": contact.email,
        "phone": contact.phone,
        "address": contact.address,
        "link": contact.linkedin_url,
    }
    for kind, value in values.items():
        if value:
            text = text.replace(PLACEHOLDERS[kind], value)
    return text


# --- The guard ----------------------------------------------------------------------------


def _walk(value: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield f"{path}.(name of a field)" if path else "(name of a field)", str(key)
            yield from _walk(child, f"{path}.{key}" if path else str(key))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for number, child in enumerate(value):
            yield from _walk(child, f"{path}[{number}]")
    elif value is not None and not isinstance(value, bool):
        yield path, value if isinstance(value, str) else str(value)


def _is_employer_text(path: str, employer_fields: Collection[str]) -> bool:
    plain = re.sub(r"\[\d+\]", "", path)
    return any(plain == name or plain.startswith(f"{name}.") for name in employer_fields)


def assert_safe_to_send(
    content: Any,
    contact: ContactDetails | None,
    *,
    employer_fields: Collection[str] = (),
) -> None:
    """Raise ``PrivacyError`` if ``content`` holds contact details.

    ``employer_fields`` are paths such as "posting" that may contain an employer's own email
    or phone number. Dad's stored details are still blocked there.
    """
    problems: list[PrivacyProblem] = []
    for path, text in _walk(content, ""):
        patterns = not _is_employer_text(path, employer_fields)
        for kind, _ in find_contact_details(text, contact, patterns=patterns):
            problem = PrivacyProblem(path, kind)
            if problem not in problems:
                problems.append(problem)
    if problems:
        raise PrivacyError(problems)


# --- Finding details in a new resume ------------------------------------------------------

_ADDRESS_HINT = re.compile(
    r"\b(?:street|st\.|road|rd\.|avenue|ave\.|villa|flat|apartment|building|bldg|block|zone|"
    r"p\.?\s?o\.?\s?box|house|floor|lane|unit)\b",
    re.IGNORECASE,
)
_NOT_A_NAME = re.compile(r"\b(?:resume|curriculum|vitae|cv|profile|contact|summary)\b", re.I)


def phone_numbers(text: str) -> list[str]:
    return [text[slice(*span)] for span in _phone_pattern_spans(text)]


def _guess_name(lines: list[str], mailbox: str) -> str | None:
    """One of the first lines, or a line further down that fits the email address.

    That line can be far down when the resume has a column at the side.
    """
    possible = [
        (number, line)
        for number, line in enumerate(lines[:60])
        if 2 <= len(line.split()) <= 5
        and not line.startswith("-")
        and not _NOT_A_NAME.search(line)
        and all(c.isalpha() or c in " .'-\u2019" for c in line)
    ]
    for _, line in possible:
        if any(len(word) > 2 and word in mailbox for word in line.casefold().split()):
            return line
    return next((line for number, line in possible if number < 5), None)


def detect_contact_details(text: str) -> ContactDetails:
    """A first guess from the top of a resume. A person always corrects it on a form."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    top = lines[:15]
    email = _EMAIL.search(text)
    phone = next(iter(_phone_pattern_spans("\n".join(top))), None)
    links = [m[0].rstrip(".,;)") for m in _URL.finditer("\n".join(top))]
    linkedin = next((link for link in links if "linkedin" in link.lower()), None)
    address = next(
        (
            line
            for line in top
            if _ADDRESS_HINT.search(line)
            and any(c.isdigit() for c in line)
            and not _EMAIL.search(line)
            and len(line) <= 160
        ),
        None,
    )
    name = _guess_name(lines, email[0].split("@")[0].casefold() if email else "")
    return ContactDetails(
        full_name=name or "Name not found",
        email=email[0] if email else None,
        phone="\n".join(top)[slice(*phone)] if phone else None,
        address=address,
        linkedin_url=linkedin,
        other_links=[link for link in links if link != linkedin],
    )

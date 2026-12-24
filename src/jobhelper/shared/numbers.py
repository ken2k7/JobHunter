"""Finds numbers in text, so "twenty-two percent" and "22%" are equal (Section 14.2)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_SMALL_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
)
_SMALL = {word: value for value, word in enumerate(_SMALL_WORDS.split())}
_TENS_WORDS = "twenty thirty forty fifty sixty seventy eighty ninety"
_TENS = {word: 10 * value for value, word in enumerate(_TENS_WORDS.split(), start=2)}
_SCALES = {
    **{"hundred": 100, "dozen": 12, "thousand": 1000, "k": 1000, "lakh": 100_000},
    **{"million": 10**6, "m": 10**6, "mn": 10**6, "billion": 10**9, "bn": 10**9},
}
_WORDS = "|".join([*_SMALL, *_TENS])
_CURRENCY = {
    **{"qar": "QAR", "qr": "QAR", "riyal": "QAR", "riyals": "QAR", "sar": "SAR", "aed": "AED"},
    **{"dirham": "AED", "dirhams": "AED", "usd": "USD", "$": "USD", "us$": "USD"},
    **{"dollar": "USD", "dollars": "USD", "eur": "EUR", "euro": "EUR", "euros": "EUR"},
    **{"\u20ac": "EUR", "gbp": "GBP", "\u00a3": "GBP", "inr": "INR", "rupees": "INR"},
    **{"\u20b9": "INR", "kwd": "KWD", "bhd": "BHD", "omr": "OMR"},
}
_MONEY = "|".join(sorted(map(re.escape, _CURRENCY), key=len, reverse=True))
_NUMBER = re.compile(
    rf"(?:(?<![a-z])(?P<before>{_MONEY})\s?)?"
    # A digit inside a name, such as ISO9001, belongs to the name and is checked there.
    r"(?<![a-z\d.,])(?P<digits>\d+(?:[.,' ]\d{3})*(?:[.,]\d+)?)"
    r"(?P<plus>\s?\+)?"
    r"(?:\s?(?P<scale>hundred|thousand|million|billion|dozen|lakh|bn|mn|[km])(?![a-z]))?"
    r"(?:\s?(?P<percent>%|percent\b|per cent\b|pct\b))?"
    rf"(?:\s?(?P<after>{_MONEY})(?![a-z]))?"
)
_SPELLED = re.compile(
    rf"(?:(?<![a-z])(?P<before>{_MONEY})\s?)?"
    rf"\b(?P<words>(?:{_WORDS}|hundred|dozen|thousand|million|billion|lakh)"
    rf"(?:[\s-]+(?:and\s+)?(?:{_WORDS}|hundred|dozen|thousand|million|billion|lakh))*)\b"
    r"(?:\s?(?P<percent>%|percent\b|per cent\b))?"
    rf"(?:\s?(?P<after>{_MONEY})(?![a-z]))?"
)
_MORE = re.compile(
    r"(?:over|more than|above|at least|exceeding|upwards of|minimum of|beyond)"
    r"(?: a (?:team|group|total) of)?\s*$"
)
_ABOUT = re.compile(
    r"(?:about|around|approximately|approx\.?|nearly|almost|up to|roughly|some|less than|under|"
    r"fewer than|close to)(?: a (?:team|group|total) of)?\s*$"
)


@dataclass(frozen=True)
class Number:
    value: Decimal
    unit: str = ""  # "%", a currency code or nothing.
    kind: str = ""  # "more" for "over 20" and "20+", "about" for "nearly 20".


def _digits(text: str) -> Decimal | None:
    plain = re.sub(r"(?<=\d)[,' .](?=\d{3}(?!\d))", "", text)
    plain = plain.replace(",", ".")
    try:
        return Decimal(plain)
    except InvalidOperation:
        return None


def _spelled(words: str) -> Decimal:
    total = current = 0
    for word in re.split(r"[\s-]+", words):
        if word in _SMALL:
            current += _SMALL[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word in {"hundred", "dozen"}:
            current = max(current, 1) * _SCALES[word]
        elif word in _SCALES:
            total += max(current, 1) * _SCALES[word]
            current = 0
    return Decimal(total + current)


def _kind(before: str, *, plus: bool = False) -> str:
    if plus or _MORE.search(before):
        return "more"
    return "about" if _ABOUT.search(before) else ""


def numbers_in(text: str) -> set[Number]:
    """Every number, percentage, amount of money and year."""
    plain = unicodedata.normalize("NFKC", text).lower().replace("\u2019", "'")
    # Arabic digits count as digits too.
    plain = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in plain)
    found = set()
    for match in _NUMBER.finditer(plain):
        value = _digits(match["digits"])
        if value is None:
            continue
        value *= _SCALES.get(match["scale"] or "", 1)
        money = _CURRENCY.get(match["before"] or match["after"] or "", "")
        kind = _kind(plain[: match.start()], plus=bool(match["plus"]))
        found.add(Number(value.normalize(), "%" if match["percent"] else money, kind))
    for match in _SPELLED.finditer(plain):
        # "4 thousand" was already read above.
        if re.search(r"\d\s?$", plain[: match.start("words")]):
            continue
        money = _CURRENCY.get(match["before"] or match["after"] or "", "")
        unit = "%" if match["percent"] else money
        found.add(Number(_spelled(match["words"]).normalize(), unit, _kind(plain[: match.start()])))
    return found


def missing_numbers(text: str, facts: str) -> list[str]:
    """Numbers in ``text`` that the facts do not state in the same way."""
    known = numbers_in(facts)
    return sorted(
        f"{number.kind} {number.value:f}{number.unit}".strip()
        for number in numbers_in(text) - known
    )

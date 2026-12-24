"""Small text helpers that several stages share."""

from __future__ import annotations

import re
import unicodedata

_COUNTRY_ALIASES = {
    "uae": "united arab emirates",
    "u a e": "united arab emirates",
    "emirates": "united arab emirates",
    "ksa": "saudi arabia",
    "kingdom of saudi arabia": "saudi arabia",
    "state of qatar": "qatar",
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "england": "united kingdom",
    "us": "united states",
    "usa": "united states",
    "united states of america": "united states",
}
_COUNTRY_CODES = {
    "qa": "qatar",
    "ae": "united arab emirates",
    "sa": "saudi arabia",
    "kw": "kuwait",
    "bh": "bahrain",
    "om": "oman",
    "gb": "united kingdom",
    "de": "germany",
    "fr": "france",
    "au": "australia",
    "nz": "new zealand",
}


def fold(text: str | None) -> str:
    """Lower case, without accents or punctuation, so small differences do not matter."""
    plain = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", plain.casefold()).strip()


def fold_country(text: str | None) -> str:
    name = fold(text)
    if name in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[name]
    # Two-letter codes such as "QA" are used in structured page data.
    if text and len(text.strip()) == 2 and text.strip().isupper():
        return _COUNTRY_CODES.get(name, name)
    return name


def contains_words(text: str, phrase: str) -> bool:
    """True when the whole phrase appears, so "SAP" does not match "ASAP"."""
    needle = fold(phrase)
    return bool(needle) and f" {needle} " in f" {fold(text)} "


def clean_text(text: str | None, limit: int = 30_000) -> str:
    """Plain text with tidy spacing. Never HTML."""
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in (text or "").splitlines()]
    joined = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    printable = "".join(c for c in joined if c == "\n" or unicodedata.category(c)[0] != "C")
    return printable.strip()[:limit]

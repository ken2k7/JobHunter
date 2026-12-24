"""Compares a job's location text with Dad's locations. Unknown is never a mismatch."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal

from jobhelper.shared.models import PreferredLocation
from jobhelper.worker.pipeline.text import contains_words, fold, fold_country

LocationMatch = Literal["match", "other_city", "mismatch", "unknown"]

GULF = {"qatar", "saudi arabia", "united arab emirates", "kuwait", "bahrain", "oman"}

# Names that clearly mean a country. "Georgia" and "Jordan" are left out because they are
# also a US state and a common name.
_COUNTRY_NAMES = (
    "afghanistan,albania,algeria,angola,argentina,armenia,australia,austria,azerbaijan,bahrain,"
    "bangladesh,belarus,belgium,bolivia,botswana,brazil,bulgaria,cambodia,cameroon,canada,chile,"
    "china,colombia,costa rica,croatia,cuba,cyprus,czech republic,denmark,dominican republic,"
    "ecuador,egypt,el salvador,estonia,ethiopia,finland,france,germany,ghana,greece,guatemala,"
    "hong kong,hungary,iceland,india,indonesia,iran,iraq,ireland,israel,italy,ivory coast,japan,"
    "kazakhstan,kenya,kuwait,kyrgyzstan,laos,latvia,lebanon,libya,lithuania,luxembourg,malaysia,"
    "maldives,malta,mauritius,mexico,moldova,mongolia,montenegro,morocco,mozambique,myanmar,"
    "namibia,nepal,netherlands,new zealand,nigeria,norway,oman,pakistan,panama,papua new guinea,"
    "paraguay,peru,philippines,poland,portugal,qatar,romania,russia,rwanda,saudi arabia,senegal,"
    "serbia,singapore,slovakia,slovenia,somalia,south africa,south korea,spain,sri lanka,sudan,"
    "sweden,switzerland,syria,taiwan,tajikistan,tanzania,thailand,tunisia,turkey,turkmenistan,"
    "uganda,ukraine,united arab emirates,united kingdom,united states,uruguay,uzbekistan,"
    "venezuela,vietnam,yemen,zambia,zimbabwe"
)
_COUNTRIES = frozenset(_COUNTRY_NAMES.split(","))


def countries_in(text: str | None) -> set[str]:
    """Countries that are clearly named in a location text such as "Doha, QA"."""
    if not text:
        return set()
    found = {name for name in _COUNTRIES if contains_words(text, name)}
    for part in re.split(r"[,;|/()]+", text):
        name = fold_country(part)
        if name in _COUNTRIES:
            found.add(name)
    return found


def match_location(
    text: str | None, wanted: Sequence[PreferredLocation], *, relocation: bool = False
) -> LocationMatch:
    if not text or not fold(text):
        return "unknown"
    named = countries_in(text)
    result: LocationMatch = "unknown"
    for place in wanted:
        country = fold_country(place.country)
        if any(contains_words(text, city) for city in place.cities) and (
            not named or country in named
        ):
            return "match"
        if country in named or contains_words(text, place.country):
            only_country = fold_country(text) == country
            if not place.cities or relocation or only_country:
                return "match"
            result = "other_city"
    if result == "unknown" and named:
        return "mismatch"
    return result

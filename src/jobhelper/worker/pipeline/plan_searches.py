"""Stage 1: decide what to search for (SPEC.md Section 11.1)."""

from __future__ import annotations

from jobhelper.shared.answers import PlannedSearch, SearchPlanAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.models import BatchPayload, Preferences, PreferredLocation
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.text import fold, fold_country

MAX_SEARCHES = 15


def batch_payload(context: Context) -> BatchPayload:
    payload = context.request.parsed_payload()
    if not isinstance(payload, BatchPayload):
        raise TypeError("This stage only runs for a batch")
    return payload


def _cities(location: PreferredLocation) -> list[str | None]:
    return [*location.cities] or [None]


def simple_searches(preferences: Preferences) -> list[PlannedSearch]:
    """Every target role in every location, used when the AI cannot help."""
    return [
        PlannedSearch(
            title=role,
            alternative_titles=[],
            city=city,
            country=location.country,
            boards=["linkedin", "indeed", "bayt"],
        )
        for role in preferences.target_roles
        for location in preferences.locations
        for city in _cities(location)
    ][:MAX_SEARCHES]


def inside_locations(search: PlannedSearch, preferences: Preferences) -> bool:
    for location in preferences.locations:
        if fold_country(search.country) != fold_country(location.country):
            continue
        cities = {fold(city) for city in location.cities}
        if not cities or not search.city or preferences.open_to_relocation:
            return True
        if fold(search.city) in cities:
            return True
    return False


def tidy_searches(found: list[PlannedSearch], preferences: Preferences) -> list[PlannedSearch]:
    """Remove repeats and anything outside Dad's locations."""
    kept: dict[tuple[str, str, str], PlannedSearch] = {}
    for search in found:
        key = (fold(search.title), fold(search.city), fold_country(search.country))
        if key[0] and key not in kept and inside_locations(search, preferences):
            kept[key] = search
    return list(kept.values())[:MAX_SEARCHES]


async def plan_searches(context: Context) -> None:
    payload = batch_payload(context)
    searches: list[PlannedSearch] = []
    try:
        answer = await context.ask(
            "plan_searches",
            SearchPlanAnswer,
            profile=payload.profile,
            preferences=payload.preferences,
        )
        searches = tidy_searches(answer.searches, payload.preferences)
    except EngineError as error:
        raise_unless_recoverable(error)
    except LimitReachedError as error:
        context.limit_reached(error)
    if not searches:
        searches = simple_searches(payload.preferences)
    context.checkpoint.save("plan_searches", list[PlannedSearch], searches)

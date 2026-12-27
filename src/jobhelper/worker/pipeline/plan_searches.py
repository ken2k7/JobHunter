"""Stage 1: decide what to search for (SPEC.md Section 11.1)."""

from __future__ import annotations

from jobhelper.shared.answers import InstructionsAnswer, PlannedSearch, SearchPlanAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import BatchPayload, Preferences, PreferredLocation
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.locations import countries_in
from jobhelper.worker.pipeline.text import fold, fold_country

MAX_SEARCHES = 15
MOST_WANTED = 20  # Roles and places, as in ``Preferences``.
FOR_THIS_SEARCH = "read_instructions"


def batch_payload(context: Context) -> BatchPayload:
    """What Dad asked for. The preferences are the ones that count for this search."""
    if context.extra:
        return context.extra.payload
    payload = context.request.parsed_payload()
    if not isinstance(payload, BatchPayload):
        raise TypeError("This stage only runs for a batch")
    if payload.instructions and context.checkpoint.has(FOR_THIS_SEARCH):
        payload.preferences = context.checkpoint.load(FOR_THIS_SEARCH, Preferences)
    return payload


def changed_by(preferences: Preferences, answer: InstructionsAnswer) -> Preferences:
    """Only what a search can use. A list that must not be empty keeps Dad's saved words."""
    places = [PreferredLocation(country=p.country, cities=p.cities) for p in answer.locations]
    changes = {
        "target_roles": answer.target_roles[:MOST_WANTED] or preferences.target_roles,
        "locations": places[:MOST_WANTED] or preferences.locations,
        "work_types": answer.work_types,
        "remote": answer.remote,
        "avoid_companies": answer.avoid_companies,
        "avoid_keywords": answer.avoid_keywords,
        "must_have": answer.must_have,
        "posted_within_days": min(max(answer.posted_within_days, 1), 365),
    }
    return preferences.model_copy(update=changes)


async def read_instructions(context: Context) -> None:
    """Dad's words for this search can name other places or roles than his saved preferences."""
    payload = batch_payload(context)
    if not payload.instructions or context.checkpoint.has(FOR_THIS_SEARCH):
        return
    preferences = payload.preferences
    try:
        answer = await context.ask(
            FOR_THIS_SEARCH,
            InstructionsAnswer,
            instructions=payload.instructions,
            preferences=preferences,
        )
        preferences = changed_by(preferences, answer)
    except (EngineError, LimitReachedError) as error:
        if isinstance(error, LimitReachedError):
            context.limit_reached(error)
        else:
            raise_unless_recoverable(error)
        # The countries can be found without AI. The later steps still read Dad's own words.
        if named := sorted(countries_in(payload.instructions)):
            places = [PreferredLocation(country=name.title()) for name in named]
            preferences = preferences.model_copy(update={"locations": places})
        context.warn("I could not fully read your instructions. Check that the jobs fit them.")
    log_event("instructions_read", places=len(preferences.locations))
    context.checkpoint.save(FOR_THIS_SEARCH, Preferences, preferences)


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


def planned_titles(searches: list[PlannedSearch]) -> list[str]:
    """Every name for the wanted work, because employers use different ones."""
    others = (name for search in searches for name in search.alternative_titles)
    return list(dict.fromkeys([*(search.title for search in searches), *others]))


async def plan_searches(context: Context) -> None:
    await read_instructions(context)
    payload = batch_payload(context)
    searches: list[PlannedSearch] = []
    try:
        answer = await context.ask(
            "plan_searches",
            SearchPlanAnswer,
            instructions=payload.instructions,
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

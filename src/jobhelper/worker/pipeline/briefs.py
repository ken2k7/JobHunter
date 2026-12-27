"""What the AI looks for on the live web, one brief for each question (SPEC.md Section 11.4)."""

from __future__ import annotations

from jobhelper.shared.models import Preferences, PreferredLocation
from jobhelper.worker.pipeline.locations import GULF
from jobhelper.worker.pipeline.text import fold_country

BRIEFS = {5: 3, 10: 5, 15: 6}  # For each number of jobs that Dad can ask for.
MORE_PLACES = 2
_GULF_BOARDS = "GulfTalent, Naukrigulf, foundit Gulf and Dubizzle"
# Job boards that the program does not search itself. They are only examples for the AI.
_BOARDS = {
    "australia": "Jora and CareerOne",
    "bahrain": _GULF_BOARDS,
    "canada": "Job Bank and Eluta",
    "egypt": "Wuzzuf and Forasna",
    "france": "France Travail, Apec and Welcome to the Jungle",
    "germany": "StepStone, the Jobsuche of the Bundesagentur für Arbeit and Jobware",
    "india": "foundit, Shine and TimesJobs",
    "ireland": "IrishJobs and Jobs.ie",
    "jordan": "Akhtaboot",
    "kenya": "BrighterMonday and MyJobMag",
    "kuwait": _GULF_BOARDS,
    "malaysia": "JobStreet and Hiredly",
    "netherlands": "Nationale Vacaturebank and Werkzoeken",
    "new zealand": "Trade Me Jobs and Jora",
    "nigeria": "Jobberman and MyJobMag",
    "oman": _GULF_BOARDS,
    "pakistan": "Rozee.pk and Mustakbil",
    "philippines": "JobStreet and Kalibrr",
    "poland": "Pracuj.pl",
    "qatar": f"{_GULF_BOARDS}, and Qatar Living",
    "saudi arabia": _GULF_BOARDS,
    "singapore": "MyCareersFuture, JobStreet and Jobsdb",
    "south africa": "PNet, Careers24 and CareerJunction",
    "spain": "InfoJobs and Tecnoempleo",
    "sri lanka": "topjobs",
    "united arab emirates": _GULF_BOARDS,
    "united kingdom": "Reed, Totaljobs and CV-Library",
    "united states": "Dice, SimplyHired and the job bank of each state",
}
_CAREER_SYSTEMS = (
    "Workday (myworkdayjobs.com), SmartRecruiters, SAP SuccessFactors, Oracle, Taleo, iCIMS, "
    "Greenhouse, Lever, Workable, Zoho Recruit, Teamtailor and Personio"
)


def _place(location: PreferredLocation) -> str:
    return ", ".join([*location.cities, location.country])


def _boards(preferences: Preferences) -> str:
    countries = dict.fromkeys(fold_country(place.country) for place in preferences.locations)
    named = dict.fromkeys(_BOARDS[name] for name in countries if name in _BOARDS)
    if set(countries) <= GULF:
        return f"job boards for the Gulf, such as {'; '.join(named)}"
    examples = f", such as {'; '.join(named)}" if named else ""
    return f"job boards that are popular there, other than LinkedIn and Indeed{examples}"


def research_briefs(preferences: Preferences) -> list[str]:
    """More jobs wanted, more briefs. Each looks somewhere else, so they find different jobs."""
    roles = ", ".join(preferences.target_roles[:6])
    places = "; ".join(_place(place) for place in preferences.locations[:6])
    age = f"Posted in the last {preferences.posted_within_days} days."
    first, *others = preferences.locations[: MORE_PLACES + 1]
    briefs = [
        f"{roles}, and other names for the same work, in {_place(first)}. {age}",
        f"{roles} at local employers in {places}, on the employers' own career pages. Think of "
        f"the large employers there that need this work, and search for each by name. {age}",
        f"{roles} in {places}, on {_boards(preferences)}. {age}",
        f"{roles} in {places}, on the career systems that companies use, such as "
        f"{_CAREER_SYSTEMS}. {age}",
        f"{roles} in {places}, at recruitment agencies that publish jobs for employers there. "
        f"{age}",
        f"Jobs in {places} that need the same experience as {roles}, but have another title or "
        f"are in another industry. {age}",
    ][: BRIEFS[preferences.batch_size]]
    # Each country gets a search of its own. Together, the first one would get all the attention.
    briefs += [
        f"{roles}, and other names for the same work, in {_place(place)}. {age}" for place in others
    ]
    return briefs

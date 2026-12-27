"""Checks that a tailored resume says nothing that the profile does not (SPEC.md Section 14.2).

This runs on the worker and again on Dad's laptop. It is ordinary code: an AI answer can only
add more rejections, never remove one. When a line is refused by mistake, Dad's own words are
used instead, so a strict rule costs style and never truth.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    Contract,
    Fact,
    Profile,
    Skill,
    TailoredExperience,
    TailoredResume,
    TailoredSection,
    Text,
)
from jobhelper.shared.numbers import missing_numbers, numbers_in
from jobhelper.shared.privacy import find_contact_details

LONGEST_HEADLINE = 120
LONGEST_LINE = 240
LONGER = 1.25  # A line that is long already may stay as long as it is, or get a little longer.

CheckName = Literal[
    "ids",
    "ownership",
    "numbers",
    "skills",
    "names",
    "strength",
    "history",
    "contact",
    "length",
    "complete",
]


@dataclass(frozen=True)
class Problem:
    line: str  # A line ID such as "headline", "summary_1" or "E1_2".
    check: CheckName
    detail: str


@dataclass(frozen=True)
class Line:
    id: str
    text: str
    source_ids: tuple[str, ...]
    job_id: str | None = None  # The job, or the other section, that this line belongs to.


class Addition(Contract):
    """A fact that Dad gave for one resume, in his own words. It is not in his profile."""

    id: Text
    place: Text  # "summary", "skills", or the ID of a job or another section.
    text: Text


def with_additions(profile: Profile, additions: Sequence[Addition]) -> Profile:
    """The profile as it counts for one resume."""
    if not additions:
        return profile
    more: dict[str, list[Addition]] = {}
    for item in additions:
        more.setdefault(item.place, []).append(item)

    def facts(place: str, known: list[Fact]) -> list[Fact]:
        return [*known, *(Fact(id=a.id, text=a.text) for a in more.get(place, []))]

    return profile.model_copy(
        update={
            "summary_facts": facts("summary", profile.summary_facts),
            "experience": [
                job.model_copy(update={"bullets": facts(job.id, job.bullets)})
                for job in profile.experience
            ],
            "skills": [
                *profile.skills,
                *(Skill(id=a.id, name=a.text, aliases=[]) for a in more.get("skills", [])),
            ],
            "other_sections": [
                section.model_copy(update={"items": facts(section.id, section.items)})
                for section in profile.other_sections
            ],
        }
    )


# --- Facts --------------------------------------------------------------------------------


def _period(start: str | None, end: str | None) -> str:
    known = [value for value in (start, end) if value and value != "unknown"]
    return " to ".join(known)


def fact_texts(profile: Profile) -> dict[str, str]:
    """What each profile ID states."""

    def joined(*parts: str | None) -> str:
        return ", ".join(part for part in parts if part and part != "unknown")

    facts = {fact.id: fact.text for fact in profile.summary_facts}
    for job in profile.experience:
        facts[job.id] = joined(job.title, job.employer, job.location, _period(job.start, job.end))
        facts.update({bullet.id: bullet.text for bullet in job.bullets})
    for item in profile.education:
        facts[item.id] = joined(item.qualification, item.institution, _period(item.start, item.end))
    for skill in profile.skills:
        facts[skill.id] = joined(skill.name, *skill.aliases)
    for certificate in profile.certifications:
        facts[certificate.id] = joined(certificate.name, certificate.issuer, certificate.year)
    for language in profile.languages:
        facts[language.id] = " ".join(part for part in (language.name, language.level) if part)
    for section in profile.other_sections:
        facts[section.id] = section.title
        facts.update({item.id: item.text for item in section.items})
    return facts


def lines_of(resume: TailoredResume) -> list[Line]:
    def line(name: str, cited: CitedText, job_id: str | None = None) -> Line:
        return Line(name, cited.text, tuple(cited.source_ids), job_id)

    return [
        line("headline", resume.headline),
        *(line(f"summary_{n}", cited) for n, cited in enumerate(resume.summary, start=1)),
        *(
            line(f"{job.experience_id}_{n}", cited, job.experience_id)
            for job in resume.experience
            for n, cited in enumerate(job.bullets, start=1)
        ),
        *(
            line(f"{section.section_id}_{n}", cited, section.section_id)
            for section in resume.other_sections
            for n, cited in enumerate(section.lines, start=1)
        ),
    ]


# --- Words --------------------------------------------------------------------------------


# A claim from one group needs a word from the same group in the facts.
_CLAIMS = tuple(
    frozenset(group.split())
    for group in (
        "led lead leads leading leader leadership supervised supervise supervises "
        "supervising supervisor supervision oversaw oversee oversees overseeing managed "
        "manage manages managing manager management directed directs directing director "
        "headed heading ran running controlled controlling",
        "created create creating designed design designing developed develop developing "
        "built build building founded founding established establish establishing launched "
        "launch launching introduced introduce introducing implemented implement "
        "implementing invented pioneered initiated initiate",
        "increased increase increasing grew grow growing growth boosted boost raised raise "
        "expanded expand expanding doubled tripled maximized maximised",
        "reduced reduce reducing reduction cut cutting lowered lower lowering decreased "
        "decrease decreasing saved save saving savings minimized minimised eliminated "
        "eliminate",
        "improved improve improving improvement optimized optimised optimize optimizing "
        "streamlined streamline streamlining enhanced enhance enhancing strengthened "
        "modernized modernised transformed transform revamped",
        "achieved achieve achieving exceeded exceed exceeding won winning awarded award "
        "awards surpassed outperformed",
        "trained train training trainer taught teach teaching coached coach coaching "
        "mentored mentor mentoring",
        "negotiated negotiate negotiating negotiation",
        "approved approve approving authorized authorised",
        "audited audit audits auditing auditor inspected inspect inspecting inspection "
        "inspections inspector",
        "recruited recruit recruiting recruitment hired hire hiring interviewed",
        "budget budgets budgeted budgeting budgetary",
        "procurement procure procured purchasing purchased sourcing sourced",
        "payroll salaries",
        "customs clearance",
        "accounting accounts accountant finance financial bookkeeping",
        "sales selling sold",
        "marketing advertising",
        "compliance compliant regulatory",
        "maintenance maintained repairs repaired",
        "contract contracts contractor contractors",
    )
)
# These words claim a level, a role or an amount. Each needs the same word in the facts.
_EXACT = frozenset(
    word
    for line in (
        "[ manager , director , head , chief , senior , principal , executive , president ,",
        "vp , ceo , coo , cfo , partner , owner , expert , expertise , specialist , master ,",
        "certified , licensed , accredited , chartered , qualified , registered , fluent ,",
        "native , bilingual , advanced , extensive , proven , strategic , award-winning ,",
        "engineer , analyst , consultant , administrator , accountant , technician ,",
        "superintendent , foreman , inspector , planner , controller , buyer , trainer ,",
        "officer , coordinator , supervisor , sole , solely , independently , personally ,",
        "entire , successfully , consistently , always , never , every , hundreds , thousands",
        ", millions , dozens , double , triple , twice , half , quarter , numerous , degree ,",
        "bachelor , masters , mba , phd , diploma , licence , license , certificate ,",
        "certification ]",
    )
    for word in line.split()
)
_HELPING = re.compile(
    r"\b(?:help|helps|helped|helping|assist|assists|assisted|assisting|support|supports|"
    r"supported|supporting|contributed|participated|took part|involved in|worked with|"
    r"shadowed|under supervision|part of (?:a|the))\b",
    re.IGNORECASE,
)
# Tools and standards that would be missed when they are written in small letters.
_TOOLS = re.compile(
    r"\b(?:sap|oracle|excel|powerpoint|autocad|primavera|salesforce|tableau|power bi|python|"
    r"java|sql|netsuite|quickbooks|sharepoint|six sigma|kaizen|lean|5s|pmp|prince2|agile|scrum|"
    r"arabic|english|hindi|urdu|french|spanish|german|tagalog|malayalam|bengali|nepali|"
    r"nebosh|iosh|osha|haccp|iso|erp|wms|tms|crm|kpis?|forklifts?|cranes?|hazmat|first aid)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+(?:[-'\u2019&./][^\W_]+)*")
# Words that a headline in Title Case may contain without a source.
_PLAIN = frozenset(
    [
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
        "within",
        "across",
        "over",
        "experience",
        "experienced",
        "professional",
        "background",
        "skills",
        "skilled",
        "years",
        "year",
    ]
)


def _stem(word: str) -> str:
    word = word.lower().replace("\u2019", "'").removesuffix("'s")
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words_in(text: str) -> set[str]:
    found: set[str] = set()
    for word in _WORD.findall(text):
        for part in (word, *re.split(r"[-/.&]", word)):
            if part:
                found.update((part.lower(), _stem(part)))
    return found


def _supported_words(cited: str, profile: Profile) -> set[str]:
    """Words in the cited facts, with the approved aliases of any skill that they name."""
    words = words_in(cited)
    folded = f" {' '.join(_WORD.findall(cited.lower()))} "
    for skill in profile.skills:
        names = [skill.name, *skill.aliases]
        if any(f" {' '.join(_WORD.findall(name.lower()))} " in folded for name in names):
            for name in names:
                words |= words_in(name)
    return words


def _names_in(text: str) -> list[str]:
    """Capitalized words and acronyms. The first word counts only if it has more capitals."""
    found = []
    starts = {0} | {match.end() for match in re.finditer(r"[.!?:]\s+", text)}
    for match in _WORD.finditer(text):
        word = match[0]
        inner = any(c.isupper() for c in word[1:])
        mixed = any(c.isdigit() for c in word) and any(c.isalpha() for c in word)
        if (
            inner
            or (mixed and word[0].isupper())
            or (word[0].isupper() and match.start() not in starts and word != "I")
        ):
            found.append(word)
    return found


# --- Checking one line --------------------------------------------------------------------


def is_original(line: Line, profile: Profile, facts: dict[str, str] | None = None) -> bool:
    """Dad's own words are true by definition, when they stand where they belong."""
    facts = facts or fact_texts(profile)
    text = _plain(line.text)
    if line.id == "headline":
        return text == _plain(profile.headline) and all(s in facts for s in line.source_ids)
    allowed = _allowed_sources(line, profile, facts)
    return any(text == _plain(facts[s]) for s in line.source_ids if s in allowed)


def _plain(text: str) -> str:
    return " ".join(text.split()).rstrip(".").casefold()


def _allowed_sources(line: Line, profile: Profile, known: Collection[str]) -> set[str]:
    """Bullets may use only facts from their own job."""
    if line.job_id is None:
        return set(known)
    facts = parts_of(profile).get(line.job_id)
    return set() if facts is None else {line.job_id, *(fact.id for fact in facts)}


def parts_of(profile: Profile) -> dict[str, list[Fact]]:
    """The jobs and the other sections, with their points."""
    return {job.id: job.bullets for job in profile.experience} | {
        section.id: section.items for section in profile.other_sections
    }


def check_line(
    line: Line,
    profile: Profile,
    contact: ContactDetails | None = None,
    facts: dict[str, str] | None = None,
) -> list[Problem]:
    facts = facts or fact_texts(profile)
    problems: list[Problem] = []

    def add(check: CheckName, detail: str) -> None:
        problems.append(Problem(line.id, check, detail))

    if find_contact_details(line.text, contact):
        add("contact", "It contains a contact detail")
    unknown = [source for source in line.source_ids if source not in facts]
    if unknown or not line.source_ids:
        add("ids", f"These sources do not exist: {', '.join(unknown) or 'none given'}")
    known = [source for source in line.source_ids if source in facts]
    allowed = _allowed_sources(line, profile, facts)
    foreign = [source for source in known if source not in allowed]
    if foreign:
        add("ownership", f"These facts belong to another part of the resume: {', '.join(foreign)}")
    if is_original(line, profile, facts):
        return problems

    cited = ". ".join(facts[source] for source in known if source in allowed)
    longest = max(LONGEST_LINE, round(len(cited) * LONGER))
    if len(line.text) > (LONGEST_HEADLINE if line.id == "headline" else longest):
        add("length", "It is too long")
    if missing := missing_numbers(line.text, cited):
        add("numbers", f"Not in the facts: {', '.join(missing)}")
    if swapped := _swapped_numbers(line.text, cited):
        add("numbers", f"The facts give another number: {', '.join(swapped)}")
    if periods := _changed_periods(line.text, cited):
        add("numbers", f"The facts give another period: {', '.join(periods)}")
    supported = _supported_words(cited, profile)
    names = [*_names_in(line.text), *_TOOLS.findall(line.text)]
    ignored = _PLAIN if line.id == "headline" else frozenset()
    strange = [
        name
        for name in dict.fromkeys(names)
        if name.lower() not in ignored and not _covered(name, supported)
    ]
    if strange:
        add("names", f"Not in the facts: {', '.join(strange)}")
    if stronger := _stronger(line.text, cited, supported):
        add("strength", f"Stronger than the facts: {', '.join(stronger)}")
    return problems


def _covered(name: str, supported: set[str]) -> bool:
    """Every part of a name such as "Power BI" or "ISO-9001" is in the facts."""
    return all(
        part.lower() in supported or _stem(part) in supported
        for part in re.findall(r"[^\W_]+", name)
    )


# A changed period changes the claim: "in one month" is not "in one year".
_PERIODS = tuple(
    frozenset(group.split())
    for group in (
        "hour hours hourly",
        "day days daily",
        "night nights nightly",
        "week weeks weekly",
        "month months monthly",
        "quarter quarters quarterly",
        "year years yearly annual annually",
    )
)
_COUNTED = re.compile(r"([^\W_]+)\s+([^\W\d_]{3,})")


def _changed_periods(text: str, cited: str) -> list[str]:
    words = {word.lower() for word in re.findall(r"[^\W_]+", _EVERY.sub(_often, text))}
    known = {word.lower() for word in re.findall(r"[^\W_]+", _EVERY.sub(_often, cited))}
    return sorted(
        word for word in words if any(word in group and not group & known for group in _PERIODS)
    )


def _counts(text: str) -> dict[str, set[str]]:
    """What each number counts: "across two shifts" gives {"shift": {"2"}}."""
    found: dict[str, set[str]] = {}
    for match in _COUNTED.finditer(text.lower()):
        for number in numbers_in(match[1]):
            found.setdefault(_stem(match[2]), set()).add(f"{number.value:f}")
    return found


def _swapped_numbers(text: str, cited: str) -> list[str]:
    known = _counts(cited)
    return sorted(
        f"{value} {word}"
        for word, values in _counts(text).items()
        if word in known
        for value in values - known[word]
    )


# "every day" means "daily". Without this, "every" alone would look like a stronger claim.
_HOW_OFTEN = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}
_EVERY = re.compile(r"\bevery (day|week|month|year)\b", re.IGNORECASE)


def _often(match: re.Match[str]) -> str:
    return _HOW_OFTEN[match[1].lower()]


def _stronger(text: str, cited: str, supported: set[str]) -> list[str]:
    text = _EVERY.sub(_often, text)
    words = {word.lower() for word in _WORD.findall(text)}
    words |= {part for word in words for part in re.split(r"[-/]", word)}
    cited_words = words_in(cited)
    found = [
        word
        for word in sorted(words)
        if any(word in group and not group & cited_words for group in _CLAIMS)
        or ((word in _EXACT or _stem(word) in _EXACT) and _stem(word) not in supported)
    ]
    if _HELPING.search(cited) and not _HELPING.search(text):
        found.append('the facts only say "helped" or similar')
    return found


# --- What a new wording leaves out --------------------------------------------------------

KEPT_WORDS = 0.75  # A new wording may be a little shorter, but it may not become a summary.
_SMALL_WORDS = _PLAIN | {"that", "this", "these", "their", "its", "it", "is", "was", "were", "be"}


def _full_words(text: str) -> list[str]:
    return [word for word in _WORD.findall(text) if word.lower() not in _SMALL_WORDS]


def lost_in(before: str, after: str, profile: Profile) -> list[str]:
    """What Dad's line says and the new one does not: numbers, names, or simply too much."""
    lost = missing_numbers(before, after)
    kept = _supported_words(after, profile)
    names = dict.fromkeys([*_names_in(before), *_TOOLS.findall(before)])
    lost += [name for name in names if not _covered(name, kept)]
    if not lost and len(_full_words(after)) < KEPT_WORDS * len(_full_words(before)):
        lost = ["details"]
    return lost


# --- Checking and repairing the whole resume ----------------------------------------------


def _original(facts: Iterable[Fact]) -> list[CitedText]:
    return [CitedText(text=fact.text, source_ids=[fact.id]) for fact in facts]


def _original_headline(profile: Profile) -> CitedText:
    ids = [
        *(fact.id for fact in profile.summary_facts),
        *(job.id for job in profile.experience),
        *profile.iter_ids(),
    ]
    return CitedText(text=profile.headline, source_ids=ids[:1] or ["headline"])


def base_resume(profile: Profile) -> TailoredResume:
    """The whole approved profile as a resume, without any change of wording or order."""
    return TailoredResume(
        headline=_original_headline(profile),
        summary=_original(profile.summary_facts),
        experience=[
            TailoredExperience(experience_id=job.id, bullets=_original(job.bullets))
            for job in profile.experience
        ],
        skill_ids=[item.id for item in profile.skills],
        education_ids=[item.id for item in profile.education],
        certification_ids=[item.id for item in profile.certifications],
        language_ids=[item.id for item in profile.languages],
        other_sections=[
            TailoredSection(section_id=section.id, lines=_original(section.items))
            for section in profile.other_sections
        ],
    )


def _lines_with_place(resume: TailoredResume) -> list[tuple[str, list[CitedText]]]:
    return [
        ("summary", resume.summary),
        *((part.experience_id, part.bullets) for part in resume.experience),
        *((part.section_id, part.lines) for part in resume.other_sections),
    ]


def missing_facts(resume: TailoredResume, profile: Profile) -> list[str]:
    """IDs of everything in the profile that has no line of its own here, in Dad's order.

    The first ID of a line says which fact it stands for. The others only support it.
    """
    there = {
        line.source_ids[0] for _, lines in _lines_with_place(resume) for line in lines
    }  # fmt: skip
    there |= {*resume.skill_ids, *resume.education_ids}
    there |= {*resume.certification_ids, *resume.language_ids}
    wanted = [fact.id for fact in profile.summary_facts]
    wanted += [fact.id for facts in parts_of(profile).values() for fact in facts]
    wanted += [item.id for item in profile.skills]
    wanted += [item.id for item in profile.education]
    wanted += [item.id for item in profile.certifications]
    wanted += [item.id for item in profile.languages]
    return [name for name in wanted if name not in there]


def complete(
    lines: Sequence[CitedText], facts: list[Fact], left_out: Collection[str]
) -> list[CitedText]:
    """One line for each fact: nothing missing, nothing put together and nothing twice.

    A missing point goes after the one that stands before it in Dad's own resume.
    """
    own = {fact.id: fact for fact in facts}
    mains = [line.source_ids[0] for line in lines]
    result: list[CitedText] = []
    done: set[str] = set()
    for line, main in zip(lines, mains, strict=True):
        if main in own and main in done:
            continue
        done.add(main)
        # Older versions of Job Helper put points together. Then Dad's own words come back.
        hides = any(s in own and s not in mains and s not in left_out for s in line.source_ids)
        if main in own and (hides or mains.count(main) > 1):
            line = CitedText(text=own[main].text, source_ids=[main])
        result.append(line)
    before: str | None = None
    for fact in facts:
        if fact.id not in done:
            if fact.id in left_out:
                continue
            spots = [n for n, line in enumerate(result, 1) if line.source_ids[0] == before]
            result.insert(spots[0] if spots else 0, CitedText(text=fact.text, source_ids=[fact.id]))
            done.add(fact.id)
        before = fact.id
    return result


def repair_structure(
    resume: TailoredResume, profile: Profile, left_out: Collection[str] = ()
) -> tuple[TailoredResume, list[Problem]]:
    """Fix what code can fix without words: the order of the jobs, and everything that is missing.

    Only what Dad himself wanted out may be missing. Its IDs are in ``left_out``.
    """
    problems: list[Problem] = []
    written: dict[str, list[CitedText]] = {}
    for place, lines in _lines_with_place(resume):
        written.setdefault(place, []).extend(lines)
    if [part.experience_id for part in resume.experience] != [job.id for job in profile.experience]:
        problems.append(Problem("experience", "history", "Jobs were missing or in another order"))

    def whole(place: str, facts: list[Fact]) -> list[CitedText]:
        given = written.get(place, [])
        lines = complete(given, facts, left_out)
        if lines != given:
            problems.append(Problem(place, "complete", "Something was missing"))
        return lines

    changes: dict[str, object] = {
        "summary": whole("summary", profile.summary_facts),
        "experience": [
            TailoredExperience(experience_id=job.id, bullets=whole(job.id, job.bullets))
            for job in profile.experience
        ],
        "other_sections": [
            TailoredSection(section_id=section.id, lines=whole(section.id, section.items))
            for section in profile.other_sections
        ],
    }
    lists = {
        "skill_ids": [item.id for item in profile.skills],
        "education_ids": [item.id for item in profile.education],
        "certification_ids": [item.id for item in profile.certifications],
        "language_ids": [item.id for item in profile.languages],
    }
    for name, allowed in lists.items():
        given = getattr(resume, name)
        kept = [item for item in dict.fromkeys(given) if item in allowed]
        missing = [item for item in allowed if item not in kept and item not in left_out]
        changes[name] = [*kept, *missing]
        if set(given) - set(allowed):
            detail = "It listed something that is not in the profile"
            problems.append(Problem(name, "skills", detail))
        if missing:
            problems.append(Problem(name, "complete", "Something was missing"))
    return resume.model_copy(update=changes), problems


def check_resume(
    resume: TailoredResume, profile: Profile, contact: ContactDetails | None = None
) -> list[Problem]:
    facts = fact_texts(profile)
    return [p for line in lines_of(resume) for p in check_line(line, profile, contact, facts)]


def use_original(
    resume: TailoredResume, profile: Profile, lines: Collection[str]
) -> TailoredResume:
    """Replace each failing line with the profile's own text for the fact that it stands for."""
    if not lines:
        return resume

    def replaced(place: str, cited: list[CitedText], facts: list[Fact]) -> list[CitedText]:
        own = {fact.id: CitedText(text=fact.text, source_ids=[fact.id]) for fact in facts}
        return [
            own.get(line.source_ids[0], line) if f"{place}_{number}" in lines else line
            for number, line in enumerate(cited, start=1)
            # A line that stands for no fact of this place has nothing to go back to.
            if f"{place}_{number}" not in lines or line.source_ids[0] in own
        ]

    parts = parts_of(profile)
    return resume.model_copy(
        update={
            "headline": _original_headline(profile) if "headline" in lines else resume.headline,
            "summary": replaced("summary", resume.summary, profile.summary_facts),
            "experience": [
                TailoredExperience(
                    experience_id=part.experience_id,
                    bullets=replaced(part.experience_id, part.bullets, parts[part.experience_id]),
                )
                for part in resume.experience
            ],
            "other_sections": [
                TailoredSection(
                    section_id=part.section_id,
                    lines=replaced(part.section_id, part.lines, parts[part.section_id]),
                )
                for part in resume.other_sections
            ],
        }
    )


def recheck_resume(
    resume: TailoredResume,
    profile: Profile,
    contact: ContactDetails,
    left_out: Collection[str] = (),
) -> tuple[TailoredResume, list[Problem]]:
    """The second check, on Dad's laptop. What the worker missed becomes Dad's own text.

    Only here can the contact details be compared, because the worker never gets them.
    """
    resume, problems = repair_structure(resume, profile, left_out)
    problems += check_resume(resume, profile, contact)
    resume = use_original(resume, profile, {problem.line for problem in problems})
    resume, _ = repair_structure(resume, profile, left_out)
    if check_resume(resume, profile):
        resume = base_resume(profile)
    return resume, problems

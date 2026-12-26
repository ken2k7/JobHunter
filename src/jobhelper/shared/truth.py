"""Checks that a tailored resume says nothing that the profile does not (SPEC.md Section 14.2).

This runs on the worker and again on Dad's laptop. It is ordinary code: an AI answer can only
add more rejections, never remove one. When a line is refused by mistake, Dad's own words are
used instead, so a strict rule costs style and never truth.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    Experience,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.numbers import missing_numbers, numbers_in
from jobhelper.shared.privacy import find_contact_details

RECENT_BULLETS = 6
OLDER_BULLETS = 3
RECENT_YEARS = 5
SUMMARY_LINES = 4
LONGEST_HEADLINE = 120
LONGEST_LINE = 240

CheckName = Literal[
    "ids", "ownership", "numbers", "skills", "names", "strength", "history", "contact", "length"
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
    job_id: str | None = None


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
    allowed = _allowed_sources(line, profile)
    return any(text == _plain(facts[s]) for s in line.source_ids if s in allowed)


def _plain(text: str) -> str:
    return " ".join(text.split()).rstrip(".").casefold()


def _allowed_sources(line: Line, profile: Profile) -> set[str]:
    """Bullets may use only facts from their own job."""
    if line.job_id is None:
        return set(profile.iter_ids())
    job = next((job for job in profile.experience if job.id == line.job_id), None)
    return {job.id, *(bullet.id for bullet in job.bullets)} if job else set()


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
    allowed = _allowed_sources(line, profile)
    foreign = [source for source in known if source not in allowed]
    if foreign:
        add("ownership", f"These facts belong to another part of the resume: {', '.join(foreign)}")
    if is_original(line, profile, facts):
        return problems

    if len(line.text) > (LONGEST_HEADLINE if line.id == "headline" else LONGEST_LINE):
        add("length", "It is too long")
    cited = ". ".join(facts[source] for source in known if source in allowed)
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


# --- Checking and repairing the whole resume ----------------------------------------------


def bullet_limit(job: Experience, today: date) -> int:
    """Six for the present job and jobs from the last five years, three for older ones."""
    if job.end is None or job.end == "unknown":
        return RECENT_BULLETS
    return RECENT_BULLETS if today.year - int(job.end[:4]) <= RECENT_YEARS else OLDER_BULLETS


def _original_bullets(job: Experience, limit: int) -> list[CitedText]:
    return [CitedText(text=b.text, source_ids=[b.id]) for b in job.bullets[:limit]]


def _original_headline(profile: Profile) -> CitedText:
    ids = [
        *(fact.id for fact in profile.summary_facts),
        *(job.id for job in profile.experience),
        *profile.iter_ids(),
    ]
    return CitedText(text=profile.headline, source_ids=ids[:1] or ["headline"])


def base_resume(profile: Profile, today: date) -> TailoredResume:
    """The approved profile as a resume, without any change of wording or order."""
    return TailoredResume(
        headline=_original_headline(profile),
        summary=[
            CitedText(text=fact.text, source_ids=[fact.id])
            for fact in profile.summary_facts[:SUMMARY_LINES]
        ],
        experience=[
            TailoredExperience(
                experience_id=job.id, bullets=_original_bullets(job, bullet_limit(job, today))
            )
            for job in profile.experience
        ],
        skill_ids=[item.id for item in profile.skills],
        education_ids=[item.id for item in profile.education],
        certification_ids=[item.id for item in profile.certifications],
        language_ids=[item.id for item in profile.languages],
    )


def _known(ids: Iterable[str], allowed: Collection[str]) -> list[str]:
    return [name for name in dict.fromkeys(ids) if name in allowed]


def repair_structure(
    resume: TailoredResume, profile: Profile, today: date
) -> tuple[TailoredResume, list[Problem]]:
    """Fix what code can fix without words: job order, limits and lists of IDs."""
    problems: list[Problem] = []
    written: dict[str, list[CitedText]] = {}
    for part in resume.experience:
        written.setdefault(part.experience_id, []).extend(part.bullets)
    order = [job.id for job in profile.experience]
    if [part.experience_id for part in resume.experience] != order:
        problems.append(Problem("experience", "history", "Jobs were missing or in another order"))
    experience = []
    for job in profile.experience:
        limit = bullet_limit(job, today)
        bullets = written.get(job.id, [])
        if len(bullets) > limit:
            problems.append(Problem(job.id, "length", f"More than {limit} points"))
        if not bullets:
            bullets = _original_bullets(job, 1 if job.id in written else limit)
        experience.append(TailoredExperience(experience_id=job.id, bullets=bullets[:limit]))
    lists = {
        "skill_ids": [item.id for item in profile.skills],
        "education_ids": [item.id for item in profile.education],
        "certification_ids": [item.id for item in profile.certifications],
        "language_ids": [item.id for item in profile.languages],
    }
    changes: dict[str, object] = {"experience": experience, "summary": resume.summary}
    for name, allowed in lists.items():
        given = getattr(resume, name)
        changes[name] = _known(given, allowed)
        if set(given) - set(allowed):
            problems.append(
                Problem(name, "skills", "It listed something that is not in the profile")
            )
    if len(resume.summary) > SUMMARY_LINES:
        problems.append(Problem("summary", "length", f"More than {SUMMARY_LINES} sentences"))
        changes["summary"] = resume.summary[:SUMMARY_LINES]
    return resume.model_copy(update=changes), problems


def check_resume(
    resume: TailoredResume, profile: Profile, contact: ContactDetails | None = None
) -> list[Problem]:
    facts = fact_texts(profile)
    return [p for line in lines_of(resume) for p in check_line(line, profile, contact, facts)]


def use_original(
    resume: TailoredResume, profile: Profile, lines: Collection[str], today: date
) -> TailoredResume:
    """Replace each failing line with the profile's own text for the fact that it cited."""
    if not lines:
        return resume
    facts = fact_texts(profile)
    sentences = {fact.id for fact in profile.summary_facts} | {
        bullet.id for job in profile.experience for bullet in job.bullets
    }

    def replaced(cited: list[CitedText], prefix: str, allowed: set[str]) -> list[CitedText]:
        failing = [f"{prefix}_{n}" in lines for n in range(1, len(cited) + 1)]
        used = {s for c, bad in zip(cited, failing, strict=True) if not bad for s in c.source_ids}
        result = []
        for item, bad in zip(cited, failing, strict=True):
            if not bad:
                result.append(item)
                continue
            # Skip facts that another line already states, so nothing appears twice.
            source = next((s for s in item.source_ids if s in allowed and s not in used), None)
            if source is not None:
                used.add(source)
                result.append(CitedText(text=facts[source], source_ids=[source]))
        return result

    summary = replaced(resume.summary, "summary", sentences)
    if resume.summary and not summary:
        summary = [CitedText(text=f.text, source_ids=[f.id]) for f in profile.summary_facts[:1]]
    experience = []
    for part, job in zip(resume.experience, profile.experience, strict=True):
        own = {bullet.id for bullet in job.bullets}
        bullets = replaced(part.bullets, part.experience_id, own)
        if not bullets:
            bullets = _original_bullets(job, bullet_limit(job, today))
        experience.append(TailoredExperience(experience_id=job.id, bullets=bullets))
    headline = _original_headline(profile) if "headline" in lines else resume.headline
    return resume.model_copy(
        update={"headline": headline, "summary": summary, "experience": experience}
    )


def recheck_resume(
    resume: TailoredResume, profile: Profile, contact: ContactDetails, today: date
) -> tuple[TailoredResume, list[Problem]]:
    """The second check, on Dad's laptop. What the worker missed becomes Dad's own text.

    Only here can the contact details be compared, because the worker never gets them.
    """
    resume, problems = repair_structure(resume, profile, today)
    problems += check_resume(resume, profile, contact)
    resume = use_original(resume, profile, {problem.line for problem in problems}, today)
    if check_resume(resume, profile):
        resume = base_resume(profile, today)
    return resume, problems

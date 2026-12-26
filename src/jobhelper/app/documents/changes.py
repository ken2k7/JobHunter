"""What is different in a tailored resume, in plain English (SPEC.md Section 14.4).

The app compares the resume with the approved profile itself. The AI only gives reasons. A change
without a reason is described and nothing more, because a reason must never be invented.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.documents.resume import clean, sentence
from jobhelper.shared.models import ChangeReason, CitedText, Profile, TailoredResume
from jobhelper.shared.truth import base_resume, fact_texts, words_in

ChangeKind = Literal["moved_up", "reworded", "shortened", "left_out", "highlighted"]
MOST_CHANGES = 8
# Words that say nothing about which change a reason belongs to.
_EMPTY = words_in(
    "a an and are as asks at be because before by comes first for from gives has in is it its job "
    "more moved needs new now of on one point posting puts so stays that the their them these "
    "this to top up was with work you your"
)


class ResumeChange(BaseModel):
    kind: ChangeKind
    what: str
    before: list[str]  # Dad's own words. Empty if only the place changed.
    after: list[str]  # Exactly as in the Word file. Empty if it was left out.
    why: str | None = None
    requirement: str | None = None  # What the posting asks for.


class _Found(BaseModel):
    """A change, with what is needed to find its reason and to choose the best eight."""

    change: ResumeChange
    section: str
    ids: set[str]
    weight: int  # A lower number is more useful to Dad.


def _is_same(one: str, other: str) -> bool:
    return clean(one).rstrip(".").casefold() == clean(other).rstrip(".").casefold()


def _is_shorter(before: str, after: str) -> bool:
    """The new text only leaves words out."""
    old, new = words_in(before), words_in(after)
    return new < old and len(after) < len(before)


def _moved_up(before: Sequence[str], after: Sequence[str]) -> set[str]:
    """Items that now stand higher among the items that stayed."""
    stayed = [item for item in before if item in after]
    return {item for index, item in enumerate(after) if index < stayed.index(item)}


def _counted(number: int, one: str, many: str) -> str:
    return one if number == 1 else f"{number} {many}"


def _points(
    section: str,
    place: str,
    owner: str | None,
    before: list[CitedText],
    after: list[CitedText],
    facts: dict[str, str],
) -> list[_Found]:
    """The changes in a list of points: the summary, or the points of one job."""
    old = {point.source_ids[0]: point.text for point in before}
    own = set(facts)
    mains: list[str] = []
    for point in after:
        known = [name for name in point.source_ids if name in own]
        mains.append(next((name for name in known if name in old), known[0] if known else ""))
    order = list(dict.fromkeys(name for name in mains if name in old))
    moved = _moved_up(list(old), order)
    found = []
    used: set[str] = set()
    for main, point in zip(mains, after, strict=True):
        cited = [name for name in point.source_ids if name in own]
        texts = [facts[name] for name in cited]
        used.update(cited)
        new = sentence(point.text)
        is_new_text = not any(_is_same(text, point.text) for text in texts)
        is_moved = main in moved and main == order[0], main in moved
        to = "to the top of" if is_moved[0] else "up in"
        kind: ChangeKind
        if is_new_text and texts:
            kind = "shortened" if _is_shorter(" ".join(texts), point.text) else "reworded"
            verb = "Shortened" if kind == "shortened" else "Reworded"
            if len(texts) > 1:
                what = f"Put {len(texts)} points together in {place}"
            elif is_moved[1]:
                what = f"{verb} this and moved it {to} {place}"
            else:
                what = f"{verb} a point in {place}"
        elif main in moved:
            kind, what = "moved_up", f"Moved this {to} {place}"
        elif main not in old:
            kind, what = "highlighted", f"Included one more point from your profile in {place}"
        else:
            continue
        change = ResumeChange(
            kind=kind,
            what=what,
            before=[sentence(text) for text in texts] if is_new_text else [],
            after=[new],
        )
        ids = {*cited, *([owner] if owner else [])}
        weight = 2 if is_moved[0] else 3 if is_new_text else 4
        found.append(_Found(change=change, section=section, ids=ids, weight=weight))
        moved.discard(main)
    left = [name for name in old if name not in used]
    if left:
        change = ResumeChange(
            kind="left_out",
            what=f"Left out {_counted(len(left), 'a point', 'points')} in {place}",
            before=[sentence(old[name]) for name in left],
            after=[],
        )
        ids = {*left, *([owner] if owner else [])}
        found.append(_Found(change=change, section=section, ids=ids, weight=5))
    return found


def _names(
    section: str, one: str, many: str, names: dict[str, str], after: list[str]
) -> list[_Found]:
    """The changes in a list of short names, such as the skills."""
    found = []
    left = [item for item in names if item not in after]
    if section == "skills" and after and _moved_up(list(names), after):
        stayed = [item for item in names if item in after]
        is_first = after[0] != stayed[0]
        what = f"Put {names[after[0]]} first in your key skills"
        change = ResumeChange(
            kind="highlighted",
            what=what if is_first else "Changed the order of your key skills",
            before=[", ".join(names[item] for item in stayed)],
            after=[", ".join(names[item] for item in after)],
        )
        found.append(_Found(change=change, section=section, ids=set(after), weight=4))
    if left:
        change = ResumeChange(
            kind="left_out",
            what=f"Left out {_counted(len(left), one, many)}",
            before=[", ".join(names[item] for item in left)],
            after=[],
        )
        found.append(_Found(change=change, section=section, ids=set(left), weight=5))
    return found


def _find(resume: TailoredResume, profile: Profile, today: date) -> list[_Found]:
    base = base_resume(profile, today)
    found = []
    new, old = clean(resume.headline.text).rstrip("."), clean(profile.headline).rstrip(".")
    if not _is_same(new, old):
        change = ResumeChange(
            kind="shortened" if _is_shorter(old, new) else "reworded",
            what="Changed the line under your name",
            before=[old],
            after=[new],
        )
        found.append(_Found(change=change, section="headline", ids=set(), weight=1))
    summary = {fact.id: fact.text for fact in profile.summary_facts}
    everything = fact_texts(profile)
    cited = {name for line in resume.summary for name in line.source_ids} - set(summary)
    facts = summary | {name: everything[name] for name in cited if name in everything}
    found += _points("summary", "your summary", None, base.summary, resume.summary, facts)
    new_points = {part.experience_id: part.bullets for part in resume.experience}
    old_points = {part.experience_id: part.bullets for part in base.experience}
    for job in profile.experience:
        found += _points(
            "experience",
            f"{clean(job.title)} at {clean(job.employer)}",
            job.id,
            old_points.get(job.id, []),
            new_points.get(job.id, []),
            {bullet.id: bullet.text for bullet in job.bullets},
        )
    skills = {item.id: clean(item.name) for item in profile.skills}
    found += _names("skills", "a skill", "skills", skills, resume.skill_ids)
    education = {item.id: clean(item.qualification) for item in profile.education}
    found += _names(
        "education", "an education entry", "education entries", education, resume.education_ids
    )
    certificates = {item.id: clean(item.name) for item in profile.certifications}
    found += _names(
        "certifications", "a certificate", "certificates", certificates, resume.certification_ids
    )
    languages = {item.id: clean(item.name) for item in profile.languages}
    return found + _names("languages", "a language", "languages", languages, resume.language_ids)


def _section_texts(resume: TailoredResume, reason: ChangeReason) -> list[str]:
    """Everything that a reason could be about, also the lines that did not change."""
    if reason.section == "summary":
        return [line.text for line in resume.summary]
    if reason.section != "experience":
        return []
    return [
        bullet.text
        for part in resume.experience
        if reason.target_id in (None, part.experience_id)
        for bullet in part.bullets
    ]


def _add_reasons(found: list[_Found], resume: TailoredResume, reasons: list[ChangeReason]) -> None:
    """Each reason goes to the one change that it talks about, or to none."""
    pairs = []
    for number, reason in enumerate(reasons):
        possible = [
            item
            for item in found
            if item.section == reason.section
            and (reason.target_id is None or not item.ids or reason.target_id in item.ids)
        ]
        words = words_in(reason.reason) - _EMPTY
        texts = _section_texts(resume, reason)
        best = max((len(words & words_in(text)) for text in texts), default=0)
        for item in possible:
            shared = len(words & words_in(" ".join([*item.change.before, *item.change.after])))
            if shared >= best and (shared or len(possible) == 1):
                pairs.append((-shared, number, found.index(item)))
    used_reasons: set[int] = set()
    for _, number, index in sorted(pairs):
        change = found[index].change
        if number not in used_reasons and change.why is None:
            used_reasons.add(number)
            change.why = sentence(reasons[number].reason)
            change.requirement = clean(reasons[number].requirement) or None


def resume_changes(
    resume: TailoredResume, profile: Profile, today: date, reasons: list[ChangeReason]
) -> list[ResumeChange]:
    """At most eight changes, in the order of the resume."""
    found = _find(resume, profile, today)
    _add_reasons(found, resume, reasons)
    best = sorted(range(len(found)), key=lambda n: (found[n].change.why is None, found[n].weight))
    return [found[n].change for n in sorted(best[:MOST_CHANGES])]

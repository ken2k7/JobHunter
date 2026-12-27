"""Writes and changes resumes with the AI. Every new line has to pass the truth checks.

The worker uses this for new jobs, and Dad's app for changes that he asks for in a chat. Both
bring their own way of asking the AI.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

from jobhelper.shared.answers import (
    ChangeResumeAnswer,
    FixLinesAnswer,
    NewOrder,
    TailorAnswer,
    VerifyAnswer,
)
from jobhelper.shared.edits import (
    Sheet,
    asked_to_join,
    asked_to_remove,
    asked_to_shorten,
    is_quote,
    reason_for,
)
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    ChangeReason,
    CitedText,
    ContactDetails,
    Profile,
    TailoredResume,
)
from jobhelper.shared.privacy import find_contact_details
from jobhelper.shared.truth import (
    Addition,
    Line,
    check_line,
    fact_texts,
    lost_in,
    with_additions,
)

HIS_WORDS = "HIS_WORDS"  # How a line cites what Dad said in the chat.


class Ask(Protocol):
    """One question for the AI. ``None``: no usable answer, and the work goes on without it."""

    def __call__[ModelT: BaseModel](
        self, task: str, model: type[ModelT], **data: Any
    ) -> Awaitable[ModelT | None]: ...


# --- Checking lines -----------------------------------------------------------------------


async def _refused_by_ai(
    ask: Ask, lines: Sequence[Line], facts: dict[str, str], check: str
) -> set[str]:
    """Line IDs that the second AI call does not support. No answer counts as a refusal."""
    if not lines:
        return set()
    names = {line.id for line in lines}
    cited = {source for line in lines for source in line.source_ids}
    answer = await ask(
        check,
        VerifyAnswer,
        cited_facts={source: text for source, text in facts.items() if source in cited},
        sentences=[
            {"sentence_id": line.id, "text": line.text, "source_ids": line.source_ids}
            for line in lines
        ],
    )
    if answer is None:
        return names
    supported = {check.sentence_id for check in answer.checks if check.result == "supported"}
    refused = {check.sentence_id for check in answer.checks if check.result == "unsupported"}
    return names - (supported - refused)


async def _failing(
    ask: Ask,
    lines: Sequence[Line],
    facts: dict[str, str],
    refuse: Callable[[Line], str],
    check: str,
) -> dict[str, str]:
    """Lines that fail, with the reason. Code decides first, then the AI may refuse more."""
    found = {line.id: problem for line in lines if (problem := refuse(line))}
    left = [line for line in lines if line.id not in found]
    for name in await _refused_by_ai(ask, left, facts, check):
        found[name] = "It says more than the facts"
    return found


async def _fix(
    ask: Ask, lines: Sequence[Line], facts: dict[str, str], failing: dict[str, str]
) -> dict[str, Line]:
    """One retry for the failing lines only."""
    lines = [line for line in lines if line.id in failing]
    cited = {source for line in lines for source in line.source_ids}
    answer = await ask(
        "fix_lines",
        FixLinesAnswer,
        cited_facts={source: text for source, text in facts.items() if source in cited},
        failing_sentences=[
            {
                "sentence_id": line.id,
                "text": line.text,
                "source_ids": line.source_ids,
                "problem": failing[line.id],
            }
            for line in lines
        ],
    )
    owners = {line.id: line.job_id for line in lines}
    return {
        new.sentence_id: Line(
            new.sentence_id, new.text, tuple(new.source_ids), owners[new.sentence_id]
        )
        for new in (answer.lines if answer else [])
        if new.sentence_id in owners
    }


async def true_lines(
    ask: Ask,
    lines: Sequence[Line],
    facts: dict[str, str],
    refuse: Callable[[Line], str],
    check: str = "verify_resume",
) -> tuple[dict[str, Line], dict[str, str]]:
    """The lines that may be used, and why the others may not."""
    good = {line.id: line for line in lines}
    if not lines:
        return good, {}
    failing = await _failing(ask, lines, facts, refuse, check)
    if failing and (fixed := await _fix(ask, lines, facts, failing)):
        still = await _failing(ask, list(fixed.values()), facts, refuse, check)
        # A refused retry is thrown away with its sources, which may be the wrong ones.
        accepted = {name: line for name, line in fixed.items() if name not in still}
        good |= accepted
        failing = {name: why for name, why in failing.items() if name not in accepted}
    if failing:
        log_event("lines_refused", number=len(failing))
    return {name: line for name, line in good.items() if name not in failing}, failing


# --- Resumes ------------------------------------------------------------------------------


@dataclass
class Rewritten:
    resume: TailoredResume
    reasons: list[ChangeReason]
    refused: int = 0  # New words that did not pass. Dad's own words are still there.
    additions: list[Addition] = field(default_factory=list)
    not_done: list[str] = field(default_factory=list)


def _requirement(text: str | None, posting: str) -> str | None:
    """Only what the posting really says may be shown as a quote from it."""
    return text if text and is_quote(text, [posting]) else None


def _is_safe(why: str) -> bool:
    return not find_contact_details(why, None)


def _in_order(sheet: Sheet, orders: Sequence[NewOrder], posting: str) -> list[ChangeReason]:
    reasons = []
    for order in orders:
        if _is_safe(order.why) and sheet.move_first(order.list_id, order.first):
            place = order.list_id
            target = None if place in ("summary", "skills") else place
            wanted = _requirement(order.requirement, posting)
            reasons.append(reason_for(sheet, place, target, order.why, wanted))
    return reasons


async def tailor(
    ask: Ask, profile: Profile, base: TailoredResume, answer: TailorAnswer, posting: str
) -> Rewritten:
    """Dad's whole resume with the changes that passed the checks."""
    sheet = Sheet(base, profile)
    facts = fact_texts(profile)
    wanted = {
        edit.line_id: edit
        for edit in answer.lines
        if edit.line_id in sheet.lines and _is_safe(edit.why)
    }
    lines = [
        Line(name, edit.text, tuple(edit.source_ids), sheet.job_of(name))
        for name, edit in wanted.items()
        if edit.text != sheet.lines[name].text
    ]

    def refuse(line: Line) -> str:
        problems = [problem.detail for problem in check_line(line, profile, None, facts)]
        return "; ".join([*problems, *_lost(sheet, line, profile)])

    good, refused = await true_lines(ask, lines, facts, refuse)
    reasons = []
    for name, line in good.items():
        edit = wanted[name]
        if line.text == sheet.lines[name].text:
            continue  # The retry went back to Dad's own words.
        # The first fact says which line this is, also after it was reworded.
        main = sheet.lines[name].source_ids[0]
        sources = list(dict.fromkeys([main, *line.source_ids]))
        if name == "headline":
            sources = list(line.source_ids)
        sheet.lines[name] = CitedText(text=line.text, source_ids=sources)
        requirement = _requirement(edit.requirement, posting)
        place = sheet.place_of(name)
        reasons.append(reason_for(sheet, place, sheet.main_fact(name), edit.why, requirement))
    reasons += _in_order(sheet, answer.order, posting)
    return Rewritten(sheet.finished(), reasons, refused=len(refused))


def _lost(sheet: Sheet, line: Line, profile: Profile) -> list[str]:
    if line.id == "headline":
        return []
    lost = lost_in(sheet.lines[line.id].text, line.text, profile)
    return [f"It leaves out what the line said before: {', '.join(lost)}"] if lost else []


async def change_resume(
    ask: Ask,
    profile: Profile,
    resume: TailoredResume,
    additions: Sequence[Addition],
    answer: ChangeResumeAnswer,
    said: Sequence[str],
    posting: str,
    contact: ContactDetails | None,
) -> Rewritten:
    """The changes that Dad asked for in a chat. ``said`` is what he wrote, word for word.

    A new fact is possible only in his own words, and a line goes only when he asks for it.
    """
    known = with_additions(profile, additions)
    sheet = Sheet(resume, known)
    result = Rewritten(resume, [], additions=list(additions))
    quotes: dict[str, str] = {}
    lines: list[Line] = []
    why: dict[str, tuple[str, str | None]] = {}
    before: dict[str, str] = {}
    places: dict[str, str] = {}

    def want(name: str, place: str | None, text: str, sources: list[str], quote: str) -> None:
        if quote and is_quote(quote, said):
            quotes[name] = quote
        owner = place if place not in (None, "summary", "skills") else None
        ids = [s for s in sources if s != HIS_WORDS]
        ids += [f"{HIS_WORDS}:{name}"] if name in quotes else []
        lines.append(Line(name, text, tuple(ids), owner))

    for edit in answer.lines:
        old = sheet.lines.get(edit.line_id)
        if old is None or edit.text == old.text or not _is_safe(edit.why):
            continue
        name = edit.line_id
        why[name] = edit.why, edit.requirement
        before[name] = old.text
        want(name, sheet.place_of(name), edit.text, edit.source_ids, edit.his_words)
    for number, extra in enumerate(answer.added, start=1):
        if extra.place not in sheet.lists or not _is_safe(extra.why):
            continue
        name = f"{extra.place}_new_{number}"
        if extra.place == "skills":
            _add_skill(sheet, known, extra.text, extra.his_words, said, result, extra.why)
            continue
        why[name] = extra.why, None
        places[name] = extra.place
        want(name, extra.place, extra.text, extra.source_ids, extra.his_words)

    facts = fact_texts(known) | {f"{HIS_WORDS}:{name}": text for name, text in quotes.items()}

    def refuse(line: Line) -> str:
        extra = [
            Addition(id=f"{HIS_WORDS}:{line.id}", place=line.job_id or "summary",
                     text=quotes[line.id])
        ] if line.id in quotes else []  # fmt: skip
        own = with_additions(known, extra)
        problems = [problem.detail for problem in check_line(line, own, contact, facts)]
        may_be_shorter = asked_to_shorten(quotes.get(line.id, ""), said)
        if line.id in before and not may_be_shorter:
            problems += _lost(sheet, line, own)
        return "; ".join(problems)

    good, refused = await true_lines(ask, lines, facts, refuse)
    result.refused = len(refused)
    for name, line in good.items():
        sources = _with_saved_words(name, line, quotes, known, result)
        if name in before:
            if name != "headline":
                sources = list(dict.fromkeys([sheet.lines[name].source_ids[0], *sources]))
            sheet.lines[name] = CitedText(text=line.text, source_ids=sources)
        else:
            sheet.add(places[name], name, CitedText(text=line.text, source_ids=sources))
        text, requirement = why[name]
        result.reasons.append(
            reason_for(
                sheet,
                sheet.place_of(name),
                sheet.main_fact(name),
                text,
                _requirement(requirement, posting),
            )
        )
    result.reasons += _take_out(sheet, answer, said, result)
    result.reasons += _in_order(sheet, answer.order, posting)
    result.resume = sheet.finished()
    if answer.not_done.strip() and _is_safe(answer.not_done):
        result.not_done.append(" ".join(answer.not_done.split()))
    return result


def _new_id(known: Profile, result: Rewritten) -> str:
    taken = {*known.iter_ids(), *(item.id for item in result.additions)}
    return next(name for n in range(1, 10_000) if (name := f"N{n}") not in taken)


def _with_saved_words(
    name: str, line: Line, quotes: dict[str, str], known: Profile, result: Rewritten
) -> list[str]:
    """What Dad said becomes a fact of this resume, when the new line really needs it."""
    mark = f"{HIS_WORDS}:{name}"
    sources = [source for source in line.source_ids if source != mark]
    if mark not in line.source_ids:
        return sources
    without = Line(line.id, line.text, tuple(sources), line.job_id)
    if sources and not check_line(without, known):
        return sources
    new = _new_id(known, result)
    place = line.job_id or "summary"
    result.additions.append(Addition(id=new, place=place, text=quotes[name]))
    return [*sources, new]


def _add_skill(
    sheet: Sheet,
    known: Profile,
    text: str,
    quote: str,
    said: Sequence[str],
    result: Rewritten,
    why: str,
) -> None:
    """A skill that Dad has named himself. Its words must be in what he wrote."""
    if not is_quote(quote, said) or not is_quote(text, [quote]):
        result.refused += 1
        return
    new = _new_id(known, result)
    result.additions.append(Addition(id=new, place="skills", text=text))
    sheet.lists["skills"].append(new)
    result.reasons.append(reason_for(sheet, "skills", new, why, None))


def _take_out(
    sheet: Sheet, answer: ChangeResumeAnswer, said: Sequence[str], result: Rewritten
) -> list[ChangeReason]:
    reasons = []
    facts = fact_texts(sheet.profile)
    jobs = {job.id for job in sheet.profile.experience}
    for item in answer.removed:
        place = sheet.place_of(item.line_id)
        if place is None:
            continue
        line = sheet.lines.get(item.line_id)
        text = line.text if line else facts[item.line_id]
        is_last = place in jobs and len(sheet.lists[place]) == 1
        wants_it = asked_to_remove(item.his_words, said, text, facts.get(place, ""))
        if not wants_it and line and asked_to_join(item.his_words, said):
            # Its facts must stand in another line of the same place now.
            others = [sheet.lines[name] for name in sheet.lists[place] if name != item.line_id]
            wants_it = any(line.source_ids[0] in other.source_ids for other in others)
        if is_last or not wants_it:
            result.not_done.append(f"I kept this line, because you didn't ask to remove it: {text}")
            continue
        target = sheet.main_fact(item.line_id)
        reasons.append(
            reason_for(sheet, place, target, f'You asked for this: "{item.his_words}"', None)
        )
        sheet.take_out(item.line_id)
    return reasons

"""What is different in a tailored resume, in plain English (SPEC.md Section 14.4).

The app compares the two Word files line by line: Dad's own file, or the version before, and the
new one. So the list says what really is in the file, also when only a place, a font or an empty
line is different. The AI only gives reasons. A change without a reason is described and nothing
more, because a reason must never be invented.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Literal

from pydantic import BaseModel

from jobhelper.app.documents import paragraphs as word
from jobhelper.app.documents.own_layout import FileLine, Places, likeness, ordered_words
from jobhelper.app.documents.paragraphs import W
from jobhelper.app.documents.resume import clean, sentence
from jobhelper.shared.models import ChangeReason, Profile, TailoredResume
from jobhelper.shared.truth import fact_texts, lines_of, words_in

ChangeKind = Literal[
    "moved", "reordered", "reworded", "shortened", "left_out", "added", "look", "gap"
]
SIMILAR = 0.4  # Below this, two lines have nothing to do with each other.
OLD_VERSION = "Older versions of Job Helper kept resumes short. You can put this back."
MY_PROFILE = "These are your own words from My profile."
ONLY_IN_PROFILE = "This is in My profile, but it was not in your resume file."
# Words that say nothing about which change a reason belongs to.
_EMPTY = words_in(
    "a an and are as asks at be because before by comes first for from gives has in is it its job "
    "more moved needs new now of on one point posting puts so stays that the their them these "
    "this to top up was with work you your"
)


class ResumeChange(BaseModel):
    kind: ChangeKind
    what: str
    before: list[str]  # Exactly as it was. Empty if only the place changed or it is new.
    after: list[str]  # Exactly as in the new file. Empty if it was left out.
    why: str | None = None
    requirement: str | None = None  # What the posting asks for.


# --- Reading a file -----------------------------------------------------------------------


def _is_heading(line: FileLine) -> bool:
    if line.is_point or not 0 < line.words.total() <= 6 or line.own_text.endswith((".", ":")):
        return False
    style = line.element.find(f"{W}pPr/{W}pStyle")
    if style is not None and str(style.get(f"{W}val", "")).startswith(("Heading", "Title")):
        return True
    return line.own_text.isupper() or bool(_look(line)[0][2])


def _look(line: FileLine) -> tuple[tuple[str, str, str, str, str], tuple[str, ...]]:
    """Font, size, bold, italic and colour of most letters, and the look of the paragraph."""
    letters: Counter[tuple[str, str, str, str, str]] = Counter()
    for run in line.element.iter(f"{W}r"):
        size = sum(len(piece.text or "") for piece in run.iterfind(f"{W}t"))
        style = run.find(f"{W}rPr")

        def value(name: str, key: str = "val", style: Any = style) -> str:
            found = None if style is None else style.find(f"{W}{name}")
            return "" if found is None else str(found.get(f"{W}{key}", "yes"))

        bold, italic = (("yes" if value(n) not in ("", "0", "false") else "") for n in ("b", "i"))
        letters[value("rFonts", "ascii"), value("sz"), bold, italic, value("color")] += size
    most = letters.most_common(1)
    side = line.element.find(f"{W}pPr/{W}jc")
    paragraph = (*word.list_look(line.element), "" if side is None else str(side.get(f"{W}val")))
    return (most[0][0] if most else ("",) * 5), (*paragraph, "bullet" if line.is_point else "")


@dataclass(eq=False)
class _Text:
    """One line of a file, with the part of the resume that it stands in."""

    line: FileLine
    place: str = "your resume"
    section: str = ""
    owner: str | None = None  # The ID of the job or section.
    facts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return clean(self.line.own_text)

    @property
    def key(self) -> str:
        return " ".join(ordered_words(self.text))


class _File:
    def __init__(self, data: bytes, profile: Profile) -> None:
        from docx import Document  # Slow to load, so not when the app starts.

        places = Places(Document(io.BytesIO(data)), profile)
        self.texts = [_Text(line) for line in places.lines]
        self._name_places(places, profile)
        for text in self.texts:
            text.facts = places.held.get(text.line, [])
        self.full = [text for text in self.texts if text.key]

    def _name_places(self, places: Places, profile: Profile) -> None:
        titles = {job.title: job.job for job in places.jobs if job.title}
        sections = {line: part.section for part in places.sections for line in part.lines}
        names = {" ".join(ordered_words(part.title)): part for part in profile.other_sections}
        skills = {" ".join(ordered_words(skill.name)) for skill in profile.skills}
        ends = {
            job.title: max((line.number for line in job.lines), default=0) for job in places.jobs
        }
        end = 0  # Until this line, everything belongs to the same job.
        place: tuple[str, str, str | None] = ("your resume", "", None)
        for text in self.texts:
            line = text.line
            end = max(end, ends.get(line, 0))
            if (job := titles.get(line)) is not None:
                name = " at ".join(filter(None, (clean(job.title), clean(job.employer))))
                place = name, "experience", job.id
            elif text.key in names:
                part = names[text.key]
                place = clean(part.title), "other", part.id
            elif line.number <= end:
                pass
            elif _is_heading(line) and line not in places.held and place[1] != "":
                # A name of a project below its own heading is still a part of this section.
                known = [other for other in self.texts if other.line in places.held]
                is_inside = any(
                    other.line.number > line.number
                    and (other.line in sections if place[1] == "other" else False)
                    for other in known
                )
                if not is_inside:
                    place = f'"{text.text}"', "", None
            elif _is_heading(line) and place[1] == "" and line not in places.held:
                place = f'"{text.text}"', "", None
            text.place, text.section, text.owner = place
            if line in places.summary:
                text.place, text.section, text.owner = "your summary", "summary", None
            elif line is places.headline:
                text.place, text.section = "the line under your name", "headline"
                text.owner = None
            elif (part_here := sections.get(line)) is not None:
                text.place, text.section = clean(part_here.title), "other"
                text.owner = part_here.id
            elif text.key and _lists_skills(text.key, skills):
                text.place, text.section, text.owner = "your skills", "skills", None


def _lists_skills(key: str, skills: set[str]) -> bool:
    found = [skill for skill in skills if skill and f" {skill} " in f" {key} "]
    return sum(len(skill.split()) for skill in found) >= 0.6 * len(key.split())


# --- Which line became which --------------------------------------------------------------


def _pairs(old: _File, new: _File, resume: TailoredResume) -> dict[_Text, _Text]:
    """For each new line, the old one that it comes from."""
    found: dict[_Text, _Text] = {}
    left: dict[str, list[_Text]] = {}
    for text in old.full:
        left.setdefault(text.key, []).append(text)
    for text in new.full:
        if same := left.get(text.key):
            here = [other for other in same if other.owner == text.owner]
            found[text] = (here or same)[0]
            same.remove(found[text])
    rest_old = [text for text in old.full if text not in set(found.values())]
    rest_new = [text for text in new.full if text not in found]
    home = {name: text for text in rest_old for name in text.facts}
    for text in rest_new:
        # The resume says which fact a line stands for, however much its words have changed.
        for line in lines_of(resume):
            if f" {' '.join(ordered_words(line.text))} " in f" {text.key} ":
                text.facts = [*dict.fromkeys([*text.facts, line.source_ids[0]])]
                other = home.get(line.source_ids[0])
                if text not in found and other is not None and line.id != "headline":
                    found[text] = other
        if text in found:
            home = {name: other for name, other in home.items() if other is not found[text]}
    used = set(found.values())
    scores = [
        (likeness(one.line.words, other.line.words) + 0.05 * (one.owner == other.owner), n, m)
        for n, one in enumerate(rest_new)
        for m, other in enumerate(rest_old)
        if one not in found and other not in used
    ]
    for score, n, m in sorted(scores, key=lambda item: (-item[0], abs(item[1] - item[2]))):
        if score >= SIMILAR and rest_new[n] not in found and rest_old[m] not in used:
            found[rest_new[n]] = rest_old[m]
            used.add(rest_old[m])
    return found


def _moved(new: _File, pairs: dict[_Text, _Text]) -> set[_Text]:
    """The fewest lines that explain the new order. Lines that went up count first."""
    texts = [text for text in new.full if text in pairs]
    places = [pairs[text].line.number for text in texts]
    order = sorted(places)
    weights = [1.0 if order.index(place) <= number else 0.99 for number, place in enumerate(places)]
    best = list(weights)
    before: list[int | None] = [None] * len(texts)
    for n in range(len(texts)):
        for m in range(n):
            if places[m] < places[n] and best[m] + weights[n] > best[n]:
                best[n], before[n] = best[m] + weights[n], m
    at = max(range(len(texts)), key=lambda n: best[n], default=None)
    stayed = set()
    while at is not None:
        stayed.add(texts[at])
        at = before[at]
    return {text for text in texts if text not in stayed}


# --- Saying it ----------------------------------------------------------------------------


def _ordinal(number: int) -> str:
    end = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{end}"


def _number_in_place(file: _File, text: _Text) -> int:
    alike = [
        other
        for other in file.full
        if (other.place, other.line.look[1:]) == (text.place, text.line.look[1:])
    ]
    return alike.index(text) + 1


def _is_shorter(before: _Text, after: _Text) -> bool:
    """The new text only leaves words out."""
    return after.line.words < before.line.words


def _look_change(old: _Text, new: _Text) -> tuple[list[str], list[str]] | None:
    """What Dad would see: the font, the size, bold, italic, the colour or the place on the line."""
    (font, size, bold, italic, colour), (*_, indent, side, bullet) = _look(old.line)
    (font2, size2, bold2, italic2, colour2), (*_, indent2, side2, bullet2) = _look(new.line)
    before, after = [], []

    def compare(one: str, other: str, name: str, empty: str) -> None:
        if one != other:
            before.append(f"{name}{one}" if one else empty)
            after.append(f"{name}{other}" if other else empty)

    compare(font, font2, "", "the usual font")
    compare(_points(size), _points(size2), "size ", "the usual size")
    compare("bold" if bold else "", "bold" if bold2 else "", "", "not bold")
    compare("italic" if italic else "", "italic" if italic2 else "", "", "not italic")
    compare(colour, colour2, "colour ", "the usual colour")
    compare("a bullet" if bullet else "", "a bullet" if bullet2 else "", "", "no bullet")
    compare(side, side2, "", "left")
    compare(indent, indent2, "indent ", "no indent")
    return (before, after) if before else None


def _points(half: str) -> str:
    return f"{int(half) / 2:g}" if half.isdigit() else half


@dataclass
class _Found:
    change: ResumeChange
    section: str
    owner: str | None
    facts: list[str]
    number: int  # Where it stands, for the order of the list.
    is_moved: bool = False


def _moves(new: _File, old: _File, moved: list[_Text], pairs: dict[_Text, _Text]) -> list[_Found]:
    """Lines with the same words in another place. One change for each part of the resume."""
    groups: dict[str, list[_Text]] = {}
    for text in moved:
        groups.setdefault(text.place, []).append(text)
    found = []
    for place, texts in groups.items():
        steps = []
        for text in texts:
            before = pairs[text]
            start, end = _number_in_place(old, before), _number_in_place(new, text)
            if before.place != place:
                steps.append((f"from {before.place}", text))
            else:
                steps.append((f"from {_ordinal(start)} to {_ordinal(end)} place", text))
        if len(steps) == 1:
            what, after = f"Moved {steps[0][0]} in {place}", [sentence(steps[0][1].text)]
        else:
            what = f"Moved {len(steps)} lines in {place}"
            after = [f"{step.capitalize()}: {sentence(text.text)}" for step, text in steps]
        first = texts[0]
        found.append(
            _Found(
                ResumeChange(kind="moved", what=what, before=[], after=after),
                first.section,
                first.owner,
                [name for text in texts for name in text.facts],
                first.line.number,
                is_moved=True,
            )
        )
    return found


def _rewritten(new: _File, old: _File, text: _Text, before: _Text, is_moved: bool) -> _Found:
    if before.section in ("headline", "summary", "skills"):
        # With new words, these places are easier to find in the old file.
        text.place, text.section, text.owner = before.place, before.section, before.owner
    kind: ChangeKind = "reworded"
    is_order = sorted(text.key.split()) == sorted(before.key.split())
    if is_order:
        kind = "reordered"
        parts = "skills" if text.section == "skills" else "sentences"
        what = "Changed the order of your skills" if parts == "skills" else (
            f"Changed the order of the words in {text.place}"
        )  # fmt: skip
    elif _is_shorter(before, text):
        kind, what = "shortened", f"Shortened a line in {text.place}"
    else:
        what = f"Reworded a line in {text.place}"
    if text.section == "headline":
        what = f"Changed {text.place}"
    if is_moved and before.place == text.place:
        start, end = _number_in_place(old, before), _number_in_place(new, text)
        what += f" and moved it from {_ordinal(start)} to {_ordinal(end)} place"
    change = ResumeChange(kind=kind, what=what, before=[before.text], after=[text.text])
    facts = [*dict.fromkeys([*text.facts, *before.facts])]
    return _Found(change, text.section, text.owner, facts, text.line.number, is_moved=is_moved)


def _gaps(old: _File, new: _File, gone: set[_Text], added: set[_Text]) -> list[_Found]:
    """Empty lines that were not there before, or that are gone."""

    def runs(file: _File, skipped: set[_Text]) -> tuple[list[int], list[_Text]]:
        counts, texts = [0], []
        for text in file.texts:
            if text in skipped:
                continue
            if text.key:
                texts.append(text)
                counts.append(0)
            elif word.is_empty(text.line.element):
                counts[-1] += 1
        return counts, texts

    before, _ = runs(old, gone)
    after, texts = runs(new, added)
    found = []
    for number, (one, other) in enumerate(zip(before, after, strict=False)):
        if one == other or not number:
            continue
        text = texts[number - 1]
        what = "There is a new empty line" if other > one else "An empty line is gone"
        change = ResumeChange(
            kind="gap", what=f"{what} in {text.place}", before=[], after=[f"After: {text.text}"]
        )
        found.append(_Found(change, "", None, [], text.line.number))
    return found


def _looks(new: _File, pairs: dict[_Text, _Text]) -> list[_Found]:
    """A look that changed in the same way on several lines is one change."""
    groups: dict[tuple[str, str], list[_Text]] = {}
    for text in new.full:
        if text in pairs and (found := _look_change(pairs[text], text)) is not None:
            groups.setdefault((", ".join(found[0]), ", ".join(found[1])), []).append(text)
    result = []
    for (before, after), texts in groups.items():
        first = texts[0]
        what = f"The look of a line changed in {first.place}"
        if len(texts) > 1:
            what = f"The look of {len(texts)} lines changed"
        change = ResumeChange(
            kind="look",
            what=what,
            before=[f"{before[0].upper()}{before[1:]}"],
            after=[f"{after[0].upper()}{after[1:]}: {first.text}"],
        )
        result.append(_Found(change, "", None, [], first.line.number))
    return result


# --- Reasons ------------------------------------------------------------------------------


def _give(found: _Found, reason: ChangeReason) -> None:
    text = sentence(reason.reason)
    if found.change.why is None:
        found.change.why = text
        found.change.requirement = clean(reason.requirement) or None
    elif text not in found.change.why:
        found.change.why = f"{found.change.why} {text}"


def _add_reasons(found: list[_Found], reasons: Sequence[ChangeReason], profile: Profile) -> None:
    """The reason of the AI for exactly this line, or for the new order of its list."""
    facts = {" ".join(ordered_words(text)) for text in fact_texts(profile).values()}
    for item in found:
        if item.change.kind in ("look", "gap"):
            continue
        own = [r for r in reasons if r.target_id in item.facts and r.section == item.section]
        if item.section == "headline":
            own = [reason for reason in reasons if reason.section == "headline"]
        if item.change.kind != "moved":
            for reason in own[:1]:
                _give(item, reason)
        if item.is_moved or item.change.kind == "reordered":
            for reason in reasons:
                if reason.section == item.section and reason.target_id == item.owner:
                    _give(item, reason)
        if item.change.why is None and item.change.kind == "added" and item.facts:
            item.change.why = ONLY_IN_PROFILE
        elif (
            item.change.why is None
            and item.change.kind in ("reworded", "shortened")
            and " ".join(ordered_words(item.change.after[0])) in facts
        ):
            item.change.why = MY_PROFILE


def _add_old_reasons(found: list[_Found], reasons: Sequence[ChangeReason]) -> None:
    """Older versions saved reasons for a whole job. Each goes to the change it talks about."""
    pairs = []
    for number, reason in enumerate(reasons):
        possible = [
            index
            for index, item in enumerate(found)
            if item.section == reason.section
            and item.change.kind not in ("look", "gap")
            and reason.target_id in (None, item.owner, *item.facts)
        ]
        words = words_in(reason.reason) - _EMPTY
        for index in possible:
            change = found[index].change
            shared = len(words & words_in(" ".join([*change.before, *change.after])))
            if shared or len(possible) == 1:
                pairs.append((-shared, number, index))
    used: set[int] = set()
    for _, number, index in sorted(pairs):
        if number not in used and found[index].change.why is None:
            used.add(number)
            _give(found[index], reasons[number])
    for item in found:
        if item.change.why is None and item.change.kind == "left_out":
            item.change.why = OLD_VERSION


# --- All changes --------------------------------------------------------------------------


def resume_changes(
    before: bytes,
    after: bytes,
    profile: Profile,
    resume: TailoredResume,
    reasons: Sequence[ChangeReason],
    *,
    is_old: bool = False,
) -> list[ResumeChange]:
    """Every difference between two Word files, in the order of the resume.

    ``is_old`` is for resumes that an older version of Job Helper has made.
    """
    old, new = _File(before, profile), _File(after, profile)
    pairs = _pairs(old, new, resume)
    moved = _moved(new, pairs)
    gone = [text for text in old.full if text not in set(pairs.values())]
    added = [text for text in new.full if text not in pairs]
    found = _moves(new, old, [t for t in new.full if t in moved and t.key == pairs[t].key], pairs)
    found += [
        _rewritten(new, old, text, pairs[text], text in moved)
        for text in new.full
        if text in pairs and text.key != pairs[text].key
    ]
    for text in added:
        change = ResumeChange(
            kind="added", what=f"Added a line to {text.place}", before=[], after=[text.text]
        )
        found.append(_Found(change, text.section, text.owner, text.facts, text.line.number))
    where = {pairs[text]: text.line.number for text in new.full if text in pairs}
    for text in gone:
        change = ResumeChange(
            kind="left_out", what=f"Left out a line of {text.place}", before=[text.text], after=[]
        )
        earlier = [where[t] for t in old.full if t in where and t.line.number < text.line.number]
        number = max(earlier, default=0)
        found.append(_Found(change, text.section, text.owner, text.facts, number))
    if is_old:
        _add_old_reasons(found, reasons)
    else:
        _add_reasons(found, reasons, profile)
    found += _looks(new, pairs)
    found += _gaps(old, new, set(gone), set(added))
    return [item.change for item in sorted(found, key=lambda item: item.number)]


def letter_changes(before: str, after: str) -> list[ResumeChange]:
    """The sentences of a cover letter that are only in the old or only in the new one."""
    one, other = (
        [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
        for text in (before, after)
    )
    found = []
    for tag, a, b, c, d in SequenceMatcher(None, one, other, autojunk=False).get_opcodes():
        if tag == "replace":
            kind, what = "reworded", "Changed the cover letter"
        elif tag == "delete":
            kind, what = "left_out", "Left out of the cover letter"
        elif tag == "insert":
            kind, what = "added", "Added to the cover letter"
        else:
            continue
        found.append(
            ResumeChange.model_validate(
                {"kind": kind, "what": what, "before": one[a:b], "after": other[c:d]}
            )
        )
    return found

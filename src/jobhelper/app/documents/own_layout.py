"""Writes a tailored resume into a copy of Dad's own Word file, so that it keeps its look.

The app finds the places of the profile's facts by their words. Only lines with new words or a new
place are touched. Everything else stays exactly as Dad made it, also lines that are not in his
profile. Nothing is removed, unless he asked for it. A file where the places cannot be found for
certain is not used at all, because a resume must never repeat something that Dad has corrected.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from functools import cache, cached_property
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from jobhelper.app.documents import paragraphs as word
from jobhelper.app.documents.paragraphs import W
from jobhelper.app.documents.resume import clean, sentence, set_properties
from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    Experience,
    Fact,
    OtherSection,
    Profile,
    TailoredExperience,
    TailoredResume,
    TailoredSection,
)
from jobhelper.shared.privacy import detect_contact_details, phone_numbers
from jobhelper.shared.truth import Addition, base_resume, complete

ProblemKind = Literal["not_word", "not_readable", "job", "dates", "points", "email", "phone"]
FOUND = 0.75  # How much of a fact must be in a paragraph.
WHOLE = 0.6  # How much of a paragraph must come from facts before it can be replaced.
CLOSE = 0.5  # A point that Dad has corrected in his profile is still this similar in the file.
NEAR = 3  # Lines between a job title and its employer.
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
_PARTS = re.compile(r"\s*(?:[,;|\u2022\u00b7\u25cf]|\s[/\u2013-]\s)\s*(?![^()]*\))")
_LABEL = re.compile(r"[^:,;|]{1,40}:\s*")


class LayoutProblem(BaseModel):
    """Why Dad's own file cannot be used. ``name`` is the job, if it is about one."""

    kind: ProblemKind
    name: str


class LayoutError(Exception):
    def __init__(self, problems: list[LayoutProblem]) -> None:
        super().__init__("+".join(sorted({problem.kind for problem in problems})))
        self.problems = problems


def _words(text: str | None) -> Counter[str]:
    plain = unicodedata.normalize("NFKD", text or "").casefold()
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return Counter(re.findall(r"[^\W_]+", plain))


def _share(part: Counter[str], whole: Counter[str]) -> float:
    """How much of ``part`` is in ``whole``."""
    size = part.total()
    return (part & whole).total() / size if size else 0.0


def likeness(one: Counter[str], other: Counter[str]) -> float:
    size = one.total() + other.total()
    return 2 * (one & other).total() / size if size else 0.0


@dataclass(eq=False)
class FileLine:
    """One paragraph of the file."""

    element: Any
    number: int
    text: str = field(init=False)
    mark: int = field(init=False)  # Letters at the start that are only a typed bullet.
    cell: Any = field(init=False)

    def __post_init__(self) -> None:
        self.read_again()
        self.cell = next(self.element.iterancestors(f"{W}tc", f"{W}txbxContent", f"{W}body"), None)

    def read_again(self) -> None:
        """Needed after new words. The next change of this line builds on them."""
        self.text = word.text_of(self.element)
        self.mark = word.typed_mark(self.text)

    @property
    def own_text(self) -> str:
        return self.text[self.mark :].strip()

    @cached_property
    def words(self) -> Counter[str]:
        return _words(self.text)

    @cached_property
    def is_point(self) -> bool:
        return word.is_list_item(self.element) or bool(self.text[: self.mark].strip())

    @cached_property
    def look(self) -> tuple[Any, ...]:
        """Lines with the same look stand in one list and can change places."""
        return (self.cell, self.is_point, *word.list_look(self.element))


def _fits(fact: Counter[str], line: FileLine) -> float:
    """Above 0 if the fact is in this line. More if the line says nothing else."""
    share = _share(fact, line.words)
    return share + _share(line.words, fact) / 2 if share >= FOUND else 0.0


@dataclass(eq=False)
class _Job:
    job: Experience
    title: FileLine | None = None
    lines: list[FileLine] = field(default_factory=list)  # Its points.


@dataclass(eq=False)
class _Section:
    section: OtherSection
    lines: list[FileLine] = field(default_factory=list)


class Places:
    """Where the facts of the profile are in the file."""

    def __init__(self, document: Any, profile: Profile) -> None:
        self.body = document.element.body
        self.profile = profile
        self.problems: list[LayoutProblem] = []
        self.home: dict[str, FileLine] = {}  # The line of each fact.
        self.held: dict[FileLine, list[str]] = {}  # The facts of each line.
        self._split_lines()
        self.lines = [FileLine(e, n) for n, e in enumerate(word.paragraphs_in(self.body))]
        self.jobs = [_Job(job) for job in profile.experience]
        self._find_titles()
        self._find_points()
        self.sections = [_Section(section) for section in profile.other_sections]
        self._find_sections()
        self.summary = self._find_summary()
        self.headline = self._find_headline()

    def _split_lines(self) -> None:
        """Some files have a whole job in one paragraph, with a line break after each point."""
        facts = [_words(b.text) for job in self.profile.experience for b in job.bullets]
        facts += [_words(fact.text) for fact in self.profile.summary_facts]
        facts += [_words(f.text) for part in self.profile.other_sections for f in part.items]
        facts.append(_words(self.profile.headline))
        for paragraph in list(word.paragraphs_in(self.body)):
            lines = [_words(line) for line in word.text_of(paragraph).split("\n")]
            lines = [line for line in lines if line]
            if len(lines) > 1 and any(
                _share(fact, line) >= FOUND and _share(line, fact) >= WHOLE
                for line in lines
                for fact in facts
            ):
                word.split_lines(paragraph)

    def _find_titles(self) -> None:
        texts = [line for line in self.lines if line.words]
        used: set[FileLine] = set()
        after = -1
        for place in self.jobs:
            title, employer = _words(place.job.title), _words(place.job.employer)
            named = [n for n, line in enumerate(texts) if _share(employer, line.words) >= FOUND]
            found: list[tuple[float, FileLine]] = []
            for n, line in enumerate(texts):
                if line in used or _share(title, line.words) < FOUND:
                    continue
                distance = min((abs(n - other) for other in named), default=None)
                if distance is None:
                    continue
                near = 1.0 if distance <= NEAR else 0.0
                in_order = 0.2 if line.number > after else 0.0
                alone = _share(line.words, title + employer)
                found.append((near + in_order + alone - distance / 100 - n / 10_000, line))
            if not found:
                self._add_problem("job", place.job)
                continue
            place.title = max(found, key=lambda item: item[0])[1]
            used.add(place.title)
            after = place.title.number

    def _add_problem(self, kind: ProblemKind, job: Experience) -> None:
        name = ", ".join(filter(None, (clean(job.title), clean(job.employer))))
        self.problems.append(LayoutProblem(kind=kind, name=name))

    def _end_of(self, place: _Job) -> int:
        """The number of the line where the next job starts."""
        start = place.title.number if place.title else -1
        later = [o.title.number for o in self.jobs if o.title and o.title.number > start]
        return min(later, default=len(self.lines))

    def _find_points(self) -> None:
        titles = {place.title for place in self.jobs}
        for place in self.jobs:
            if place.title is None or not place.job.bullets:
                continue
            start, end = place.title.number, self._end_of(place)
            facts = {bullet.id: _words(bullet.text) for bullet in place.job.bullets}
            for name, fact in facts.items():
                scores = [
                    # Two jobs can have the same words. Then the one below this title counts.
                    (_fits(fact, line) + (0.3 if start <= line.number < end else 0.0), line)
                    for line in self.lines
                    if line.words and _fits(fact, line)
                ]
                if scores:
                    self._keep(name, max(scores, key=lambda item: (item[0], -item[1].number))[1])
            self._pair_the_rest(facts, [x for x in self.lines[start:end] if x not in titles])
            place.lines = self._lines_of(facts)
            if not place.lines or any(line in titles for line in place.lines):
                self._add_problem("points", place.job)
        for place in self.jobs:
            if place.title and not self._has_same_years(place, place.title):
                self._add_problem("dates", place.job)

    def _pair_the_rest(self, facts: dict[str, Counter[str]], lines: list[FileLine]) -> None:
        """A point that Dad has corrected in his profile is still in the file with older words."""
        free = [line for line in lines if line.is_point and line.words and line not in self.held]
        pairs = [
            (likeness(fact, line.words), name, line)
            for name, fact in facts.items()
            if name not in self.home
            for line in free
        ]
        for alike, name, line in sorted(pairs, key=lambda item: -item[0]):
            if alike >= CLOSE and name not in self.home and line not in self.held:
                self._keep(name, line)

    def _find_sections(self) -> None:
        for place in self.sections:
            taken = set(self.held) | {job.title for job in self.jobs}
            free = [line for line in self.lines if line.words and line not in taken]
            facts = {item.id: _words(item.text) for item in place.section.items}
            heading = _words(place.section.title)
            starts = [x.number for x in free if likeness(heading, x.words) >= FOUND]
            for name, fact in facts.items():
                scores = [
                    (_fits(fact, line) + (0.3 if starts and line.number > starts[0] else 0), line)
                    for line in free
                    if _fits(fact, line)
                ]
                if scores:
                    self._keep(name, max(scores, key=lambda item: (item[0], -item[1].number))[1])
            place.lines = self._lines_of(facts)

    def _keep(self, name: str, line: FileLine) -> None:
        self.home[name] = line
        self.held.setdefault(line, []).append(name)

    def _lines_of(self, names: Iterable[str]) -> list[FileLine]:
        found = {self.home[name] for name in names if name in self.home}
        return sorted(found, key=lambda line: line.number)

    def _has_same_years(self, place: _Job, title: FileLine) -> bool:
        """Dad may have corrected a date in his profile and not in the file."""
        known = {d[:4] for d in (place.job.start, place.job.end) if d and d != "unknown"}
        others = {other.title for other in self.jobs if other is not place}
        years = set(_YEAR.findall(title.text))
        for step in (1, -1):
            seen = 0
            number = title.number + step
            while 0 <= number < len(self.lines) and seen < 2:
                line = self.lines[number]
                number += step
                if line in self.held or line in others:
                    break
                if line.words:
                    seen += 1
                    years.update(_YEAR.findall(line.text))
        return not years or known <= years

    def _find_summary(self) -> list[FileLine]:
        facts = {fact.id: _words(fact.text) for fact in self.profile.summary_facts}
        taken = set(self.held) | {place.title for place in self.jobs}
        for name, fact in facts.items():
            scores = [(_fits(fact, line), line) for line in self.lines if line not in taken]
            best = max(scores, key=lambda item: (item[0], -item[1].number), default=(0.0, None))
            if best[0] and best[1]:
                self._keep(name, best[1])
        lines = self._lines_of(facts)
        all_words = sum(facts.values(), Counter[str]())
        # Dad's sentences can say more than the facts, but not mostly other things.
        if any(_share(line.words, all_words) < WHOLE - 0.1 for line in lines):
            for name in facts:
                if (line := self.home.pop(name, None)) is not None:
                    self.held.pop(line, None)
            return []
        return lines

    def _find_headline(self) -> FileLine | None:
        headline = _words(self.profile.headline)
        taken = set(self.held) | {place.title for place in self.jobs}
        first_job = min((p.title.number for p in self.jobs if p.title), default=len(self.lines))
        for line in self.lines:
            if (
                line not in taken
                and line.number < first_job
                and _share(headline, line.words) >= 0.9
                and _share(line.words, headline) >= 0.9
            ):
                return line
        return None


def _is_same(one: str, other: str) -> bool:
    return clean(one).rstrip(".").casefold() == clean(other).rstrip(".").casefold()


# --- New words inside a line --------------------------------------------------------------


def _window(text: str, fact: str) -> tuple[int, int] | None:
    """The letters of this line that say the fact. A line can say more than one."""
    wanted = _words(fact)
    ends = len(re.findall(r"[.!?;](?=\s+\S)", fact))
    tokens = [(m.start(), m.end(), _words(m[0])) for m in re.finditer(r"\S+", text)]
    best: tuple[float, float, tuple[int, int]] | None = None
    for first, (start, _, words) in enumerate(tokens):
        if not words & wanted:
            continue
        seen: Counter[str] = Counter()
        shared, stops = 0, -ends
        for _, end, more in tokens[first : first + 3 * wanted.total() + 4]:
            for name, count in more.items():
                shared += max(
                    min(seen[name] + count, wanted[name]) - min(seen[name], wanted[name]), 0
                )
                seen[name] += count
            if more & wanted:
                # Other words between are normal, but a fact doesn't go over two sentences.
                score = shared - 0.2 * (seen.total() - shared) - max(stops, 0)
                score += 0.1 * _starts_sentence(text, start) + 0.1 * _ends_sentence(text, end)
                if best is None or score > best[0]:
                    alike = 2 * shared / (seen.total() + wanted.total())
                    best = score, alike, (start, end)
            stops += text[end - 1] in ".!?;"
    return best[2] if best and best[1] >= CLOSE else None


def _starts_sentence(text: str, start: int) -> bool:
    before = text[:start].rstrip()
    return not before or before[-1] in ".!?;:\u2022|"


def _ends_sentence(text: str, end: int) -> bool:
    return text[:end].rstrip()[-1:] in tuple(".!?;") or not text[end:].strip()


def _with_new_words(text: str, fact: str, new: str) -> str | None:
    """The line with new words for one of its facts. ``None`` if they don't fit into it."""
    place = _window(text, fact)
    if place is None:
        return None
    start, end = place
    old = text[start:end]
    if _is_same(old, new):
        return text
    if not _is_same(old, fact):
        # Dad's line has words that his profile doesn't have. These may not get lost.
        ours, theirs = old.split(), fact.split()
        steps = SequenceMatcher(
            None,
            [" ".join(_words(word)) for word in ours],
            [" ".join(_words(word)) for word in theirs],
            autojunk=False,
        ).get_opcodes()
        if any(tag == "delete" and len(_words(" ".join(ours[a:b]))) for tag, a, b, _, _ in steps):
            if not _is_same(new, fact):
                return None
            parts = [ours[a:b] if tag in ("equal", "delete") else theirs[c:d]
                     for tag, a, b, c, d in steps]  # fmt: skip
            new = " ".join(word for part in parts for word in part)
    whole = _starts_sentence(text, start) and _ends_sentence(text, end)
    if not whole and not _is_same(new, fact) and likeness(_words(new), _words(fact)) < 0.9:
        return None  # A few words in the middle of a sentence can't become a sentence.
    new = clean(new)
    if new[-1:] == ".":
        new = new[:-1]
    if old[-1] in ".;,":
        new += old[-1]
    if old.isupper() and len(old) > 1:
        new = new.upper()
    elif old[0].islower() and new[0].isupper() and new[1:2].islower():
        new = new[0].lower() + new[1:]
    return text[:start] + new + text[end:]


def _write(line: FileLine, text: str) -> None:
    """Puts new words into a paragraph and keeps its look."""
    old = line.own_text
    if _is_same(old, text):
        return
    if old.isupper():
        text = text.upper()
    word.change_words(line.element, line.mark, text)


@dataclass(eq=False)
class _Place:
    """One list of facts in the file: the summary, the points of a job or another section."""

    facts: list[Fact]
    lines: list[FileLine]
    start: FileLine | None = None  # The title of the job.


class _Writer:
    def __init__(
        self,
        document: Any,
        profile: Profile,
        additions: Sequence[Addition] = (),
        left_out: Collection[str] = (),
    ) -> None:
        self.places = Places(document, profile)
        self.profile = profile
        self.base = base_resume(profile)
        self.additions = additions
        self.left_out = left_out

    def write(self, resume: TailoredResume) -> TailoredResume:
        """Returns the resume as it stands in the file."""
        places = self.places
        empty = {row for row in places.body.iter(f"{W}tr") if word.is_empty_row(row)}
        points = {part.experience_id: part.bullets for part in resume.experience}
        others = {part.section_id: part.lines for part in resume.other_sections}
        written = resume.model_copy(
            update={
                "experience": [
                    TailoredExperience(
                        experience_id=place.job.id,
                        bullets=self._write_points(
                            _Place(place.job.bullets, place.lines, place.title),
                            points.get(place.job.id, []),
                        ),
                    )
                    for place in places.jobs
                ],
                "other_sections": [
                    TailoredSection(
                        section_id=place.section.id,
                        lines=self._write_points(
                            _Place(place.section.items, place.lines),
                            others.get(place.section.id, []),
                        ),
                    )
                    for place in places.sections
                ],
                "headline": self._write_headline(resume.headline),
                "summary": self._write_points(
                    _Place(self.profile.summary_facts, places.summary), resume.summary
                ),
                "skill_ids": self._write_skills(resume.skill_ids),
                # These stay as Dad wrote them.
                "education_ids": [item.id for item in self.profile.education],
                "certification_ids": [item.id for item in self.profile.certifications],
                "language_ids": [item.id for item in self.profile.languages],
            }
        )
        word.remove_empty_rows(places.body, empty)
        self._drop_old_text_boxes()
        return written

    def _drop_old_text_boxes(self) -> None:
        """The copies for very old versions of Word still have the old words."""
        for copy in list(self.places.body.iter(f"{word.MC}Fallback")):
            if any(True for _ in copy.iter(f"{W}txbxContent")):
                copy.getparent().remove(copy)

    # --- Points ---------------------------------------------------------------------------

    def _write_points(self, place: _Place, wanted: Sequence[CitedText]) -> list[CitedText]:
        """Returns them in the order of the file."""
        home = self.places.home
        own = {fact.id: CitedText(text=fact.text, source_ids=[fact.id]) for fact in place.facts}
        if not place.lines and place.start is None:
            return []  # Dad's file has no such part.
        # A point stays as it is, unless Dad asked to leave it out.
        wanted = complete(wanted, place.facts, self.left_out)
        known = {item.source_ids[0]: item for item in wanted if item.source_ids[0] in home}
        rank = {name: number for number, name in enumerate(known)}
        is_moved = [name for name in known if name in own] != [n for n in own if n in known]
        written: list[CitedText] = []
        for group in self._groups(place.lines):
            written += self._write_group(group, known, rank if is_moved else {}, own)
        for number, item in enumerate(wanted):
            if item.source_ids[0] not in home:
                before = [other for other in wanted[:number] if other in written]
                self._add_line(place, item, before[-1] if before else None, written)
        return written

    def _groups(self, lines: list[FileLine]) -> list[list[FileLine]]:
        """Lines that can change places: one after the other, with the same look.

        A heading between them, such as the name of a project, keeps them apart.
        """
        groups: list[list[FileLine]] = []
        for line in lines:
            last = groups[-1][-1] if groups else None
            between = self.places.lines[last.number + 1 : line.number] if last else []
            if last and last.look == line.look and not any(
                other.words and other.look != line.look for other in between
            ):  # fmt: skip
                groups[-1].append(line)
            else:
                groups.append([line])
        return groups

    def _write_group(
        self,
        lines: list[FileLine],
        known: dict[str, CitedText],
        rank: dict[str, int],
        own: dict[str, CitedText],
    ) -> list[CitedText]:
        held = self.places.held
        texts: dict[FileLine, str] = {}
        items: dict[FileLine, list[CitedText]] = {}
        for line in lines:
            texts[line], items[line] = self._line_text(line, held[line], known, rank, own)
        kept = [line for line in lines if texts[line]]
        order = kept
        if rank:
            order = sorted(kept, key=lambda x: min(rank.get(i.source_ids[0], 0) for i in items[x]))
        # The last paragraph of a list often has more space below, so it is never the one to go.
        slots = [*kept[:-1], lines[-1]] if kept else []
        new = {line: slot.element for slot, line in zip(slots, order, strict=True)}
        content = {
            line: word.take_content(line.element)
            for slot, line in zip(slots, order, strict=True)
            if slot is not line
        }
        for line in order:
            if line in content:
                word.put_content(new[line], content[line])
                _write(FileLine(new[line], line.number), texts[line])
            else:
                _write(line, texts[line])
        for line in lines:
            if line not in slots:
                self._remove(line, new[order[-1]] if order else None)
        if not order:
            self._remove_caption(lines)
        for line in lines:  # From here on, each line stands where its words are.
            line.element = new.get(line)
            if line.element is not None:
                line.read_again()
        return [item for line in order for item in items[line]]

    def _line_text(
        self,
        line: FileLine,
        names: list[str],
        known: dict[str, CitedText],
        rank: dict[str, int],
        own: dict[str, CitedText],
    ) -> tuple[str, list[CitedText]]:
        """The new words of one line, and what it says then. No words: the line goes."""
        text = line.own_text
        windows = {n: _window(text, own[n].text) or (0, 0) for n in names}
        names = sorted(names, key=lambda name: windows[name])
        if len(names) == 1 and names[0] not in known:
            return "", []
        if rank and len(names) > 1:
            new = self._sentences(text, names, windows, known, rank, own)
            if new is not None:
                return new
        items = []
        for name in reversed(names):
            fact = own[name].text
            if name not in known:
                if (place := _window(text, fact)) is not None:
                    text = " ".join((text[: place[0]] + text[place[1] :]).split())
                continue
            new_text = _with_new_words(text, fact, known[name].text)
            # New words that don't fit into Dad's line are not used at all.
            items.append(known[name] if new_text is not None else own[name])
            text = new_text if new_text is not None else text
        return (text if _words(text) else ""), items[::-1]

    @staticmethod
    def _sentences(
        text: str,
        names: list[str],
        windows: dict[str, tuple[int, int]],
        known: dict[str, CitedText],
        rank: dict[str, int],
        own: dict[str, CitedText],
    ) -> tuple[str, list[CitedText]] | None:
        """Whole sentences in one paragraph can change places too."""
        position = 0
        for name in names:
            start, end = windows[name]
            if text[position:start].strip() or not _ends_sentence(text, end):
                return None
            if not _is_same(text[start:end], own[name].text):
                return None  # Dad's sentence says more than his profile.
            position = end
        if text[position:].strip():
            return None
        items = sorted((known[name] for name in names if name in known),
                       key=lambda item: rank[item.source_ids[0]])  # fmt: skip
        if [item.source_ids[0] for item in items] == [name for name in names if name in known]:
            return None
        return " ".join(sentence(item.text) for item in items), items

    def _remove(self, line: FileLine, pictures_to: Any | None) -> None:
        """Takes out a line, and an empty line after it that would leave a gap."""
        following = line.element.getnext()
        previous = line.element.getprevious()
        word.remove(line.element, pictures_to=pictures_to)
        if all(x is not None and x.tag == f"{W}p" and word.is_empty(x)
               for x in (previous, following)):  # fmt: skip
            word.remove(following)

    def _remove_caption(self, lines: list[FileLine]) -> None:
        """A line such as "Other duties:" goes when nothing stands below it any more."""
        others = self.places.lines
        first, last = lines[0], lines[-1]
        above = next((x for x in reversed(others[: first.number]) if x.words), None)
        below = next((x for x in others[last.number + 1 :] if x.words), None)
        if (
            above is not None
            and above not in self.places.held
            and above.own_text.endswith(":")
            and (below is None or below.look != last.look)
            and all(x in lines or not x.words for x in others[first.number : last.number])
        ):
            word.remove(above.element)

    def _add_line(
        self, place: _Place, item: CitedText, before: CitedText | None, written: list[CitedText]
    ) -> None:
        """One more line, right after the one that stands before it in the resume."""
        there = [line for line in place.lines if line.element is not None]
        by_name = {name: line for line in there for name in self.places.held.get(line, [])}
        at = by_name.get(before.source_ids[0]) if before else None
        neighbour = at or (there[0] if there else None)
        text = sentence(item.text)
        if neighbour is None:
            neighbour = self._end_of_title(place)
            pattern = next((x for x in self.places.held if x.is_point and x.element is not None),
                           neighbour)  # fmt: skip
            element = word.copy_after(neighbour.element, pattern.element)
        elif not neighbour.is_point and len(self.places.held.get(neighbour, [])) > 1:
            # Dad wrote sentences and no points, so this becomes one more sentence.
            old = neighbour.own_text
            end = (_window(old, before.text) or (0, len(old)))[1] if before else 0
            whole = " ".join(
                part for part in (sentence(old[:end]), text, old[end:].strip()) if part
            )
            word.change_words(neighbour.element, neighbour.mark, whole)
            neighbour.read_again()
            self.places.held[neighbour].append(item.source_ids[0])
            written.insert(written.index(before) + 1 if before else len(written), item)
            return
        else:
            element = word.copy_after(neighbour.element)
            if at is None:  # It is the first one now, so the others move down by one.
                neighbour.element.addprevious(element)
        line = FileLine(element, neighbour.number)
        ends = neighbour.own_text.endswith(".") or not neighbour.is_point
        word.replace_text(element, line.mark, text if ends else text.rstrip("."))
        self.places.held[line] = [item.source_ids[0]]
        place.lines.append(line)
        written.insert(written.index(before) + 1 if before else 0, item)

    def _end_of_title(self, place: _Place) -> FileLine:
        """The last line with the title, the employer and the dates."""
        assert place.start is not None  # noqa: S101 - checked by the caller
        last = place.start
        titles = {job.title for job in self.places.jobs}
        for line in self.places.lines[last.number + 1 : last.number + 1 + NEAR]:
            if not line.words or line in titles or line in self.places.held or line.is_point:
                break
            if line.words.total() > 12 or line.cell is not last.cell:
                break
            last = line
        return last

    # --- The rest -------------------------------------------------------------------------

    def _write_headline(self, headline: CitedText) -> CitedText:
        line = self.places.headline
        if line is None:  # Dad's file has no such line.
            return self.base.headline
        _write(line, clean(headline.text).rstrip("."))
        return headline

    def _write_skills(self, chosen: list[str]) -> list[str]:
        """Skills in one line, such as "Excel, SAP, Forklift", get a new order. None is lost."""
        skills = {skill.id: (skill.name, *skill.aliases) for skill in self.profile.skills}
        base = list(skills)
        more = {a.id: a.text for a in self.additions if a.place == "skills" and a.id in chosen}
        names = {" ".join(_words(n)): key for key, all_names in skills.items() for n in all_names}
        is_moved = [name for name in chosen if name in skills] != [n for n in base if n in chosen]
        order = [*chosen, *(name for name in base if name not in chosen)]
        written: list[str] = []
        last: FileLine | None = None
        for line in self.places.lines:
            if line in self.places.held or line.element is None or line.element.getparent() is None:
                continue
            text = line.text[line.mark :]
            label = _LABEL.match(text)
            start = line.mark + (label.end() if label else 0)
            listed = line.text[start:].strip()
            parts = [part for part in _PARTS.split(listed.rstrip(".")) if part]
            ids = [names.get(" ".join(_words(part)), "") for part in parts]
            if not parts or not all(ids) or "\n" in listed or "\t" in listed:
                continue
            by_id = dict(zip(ids, parts, strict=True))
            wanted = [name for name in (order if is_moved else ids) if name in by_id]
            wanted = [name for name in wanted if name not in self.left_out]
            if len(by_id) != len(parts):
                written += [name for name in ids if name not in written]
                continue
            if not wanted:
                word.remove(line.element)
                continue
            if len(parts) > 1 and more:
                by_id |= {name: clean(skill) for name, skill in more.items()}
                wanted += more
                more = {}
            written += wanted
            last = line
            if wanted != ids:
                between = _PARTS.search(listed)
                gap = between[0] if between else ", "
                end = "." if listed.endswith(".") else ""
                word.replace_text(line.element, start, gap.join(by_id[n] for n in wanted) + end)
        for name, skill in more.items() if last else ():  # Each skill has a line of its own.
            element = word.copy_after(last.element)  # type: ignore[union-attr]
            word.replace_text(element, last.mark, clean(skill))  # type: ignore[union-attr]
            written.append(name)
        rest = [name for name in base if name not in written and name not in self.left_out]
        return [*dict.fromkeys(written), *rest]


class OwnLayout:
    """Dad's own Word file as the place for a resume. ``LayoutError`` if it cannot be used."""

    def __init__(self, file: Path, text: str, profile: Profile, contact: ContactDetails) -> None:
        self.file = file
        self._data = file.read_bytes()
        self._profile = profile
        self._contact = contact
        places = Places(self._open(), profile)
        problems = [*places.problems, *_other_contact(text, contact)]
        if problems:
            raise LayoutError(problems)
        #: Parts of the profile that the file does not have. They are not in new resumes.
        self.not_found = _not_found(text, profile, places)
        #: Lines of the file that are not in the profile. They stay in every resume.
        self.not_in_profile = _not_in_profile(places, contact)

    def _open(self) -> Any:
        from docx import Document  # Slow to load, so not when the app starts.

        document = Document(io.BytesIO(self._data))
        word.drop_history(document.element.body)
        relations = document.part.rels
        for name in [n for n, r in relations.items() if "/comments" in r.reltype.lower()]:
            relations.pop(name)
        return document

    def make(
        self,
        resume: TailoredResume,
        now: datetime,
        additions: Sequence[Addition] = (),
        left_out: Collection[str] = (),
    ) -> tuple[bytes, TailoredResume]:
        """The file, and the resume as it stands in it.

        ``additions`` are facts that Dad gave for this resume only, and ``left_out`` the ones that
        he does not want in it.
        """
        document = self._open()
        writer = _Writer(document, self._profile, additions, left_out)
        before = [line.words for line in writer.places.lines if line.words]
        written = writer.write(resume)
        set_properties(document, self._contact, now)
        file = io.BytesIO()
        document.save(file)
        data = file.getvalue()
        self._check(data, written, before, len(left_out))
        return data, written

    @cache  # noqa: B019 - Only a few of these exist, and each belongs to one file.
    def original(self) -> bytes:
        """Dad's file without any change, to compare a resume with it."""
        document = self._open()
        file = io.BytesIO()
        document.save(file)
        return file.getvalue()

    def _check(
        self, data: bytes, written: TailoredResume, before: list[Counter[str]], removed: int
    ) -> None:
        """Every line and every job must still be there. Otherwise the file is not used."""
        from docx import Document

        body = Document(io.BytesIO(data)).element.body
        lines = [" ".join(ordered_words(word.text_of(p))) for p in word.paragraphs_in(body)]
        text = f" {' '.join(lines)} "
        after = [_words(line) for line in lines if line]
        if len(after) < len(before) - 2 * removed:
            raise LayoutError([LayoutProblem(kind="points", name="")])
        for part, job in zip(written.experience, self._profile.experience, strict=True):
            for wanted in (bullet.text for bullet in part.bullets):
                if f" {' '.join(ordered_words(wanted))} " not in text and not any(
                    _share(_words(wanted), line) >= FOUND for line in after
                ):
                    raise LayoutError([LayoutProblem(kind="points", name=clean(job.title))])
            found = _words(text)
            if min(_share(_words(name), found) for name in (job.title, job.employer)) < FOUND:
                raise LayoutError([LayoutProblem(kind="job", name=clean(job.title))])


def ordered_words(text: str) -> list[str]:
    return list(re.findall(r"[^\W_]+", unicodedata.normalize("NFKD", text).casefold()))


def _other_contact(text: str, contact: ContactDetails) -> list[LayoutProblem]:
    """Dad may have a new phone number or email address, and the file still has the old one."""
    problems = []
    if (
        contact.email
        and detect_contact_details(text).email
        and contact.email.casefold() not in text.casefold()
    ):
        problems.append(LayoutProblem(kind="email", name=""))
    digits = re.sub(r"\D", "", contact.phone or "")[-7:]
    if digits and phone_numbers(text) and digits not in re.sub(r"\D", "", text):
        problems.append(LayoutProblem(kind="phone", name=""))
    return problems


def _not_found(text: str, profile: Profile, places: Places) -> list[str]:
    words = _words(text)
    items: list[tuple[str, list[str]]] = [
        *((skill.name, [skill.name, *skill.aliases]) for skill in profile.skills),
        *((item.qualification, [item.qualification]) for item in profile.education),
        *((item.name, [item.name]) for item in profile.certifications),
        *((item.name, [item.name]) for item in profile.languages),
        *((place.section.title, []) for place in places.sections if not place.lines),
    ]
    return [
        clean(shown)
        for shown, names in items
        if not any(_share(_words(name), words) >= FOUND for name in names)
    ]


def _not_in_profile(places: Places, contact: ContactDetails) -> list[str]:
    """Only lines that say something. A heading or a date is not worth a message."""
    profile = places.profile
    known = _words(
        " ".join([profile.model_dump_json(), contact.model_dump_json()]).replace("_", " ")
    )
    titles = {job.title for job in places.jobs}
    return [
        clean(line.own_text)
        for line in places.lines
        if line.words.total() >= 5
        and line not in places.held
        and line not in titles
        and _share(line.words, known) < WHOLE
    ]

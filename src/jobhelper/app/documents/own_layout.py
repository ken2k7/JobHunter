"""Writes a tailored resume into a copy of Dad's own Word file, so that it keeps its look.

The app finds the places of the profile's facts by their words. Only these places change: the line
under the name, the summary, the points of each job and lines with several skills. Everything else
stays as Dad made it. A file where the places cannot be found for certain is not used at all,
because a resume must never miss a job or repeat something that Dad has corrected.
"""

from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property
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
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.privacy import detect_contact_details, phone_numbers
from jobhelper.shared.truth import base_resume

ProblemKind = Literal["not_word", "not_readable", "job", "dates", "points", "email", "phone"]
FOUND = 0.75  # How much of a fact must be in a paragraph.
WHOLE = 0.6  # How much of a paragraph must come from facts before it can be replaced.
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


@dataclass(eq=False)
class _Line:
    """One paragraph of the file."""

    element: Any
    number: int
    text: str = field(init=False)
    mark: int = field(init=False)  # Letters at the start that are only a typed bullet.
    cell: Any = field(init=False)

    def __post_init__(self) -> None:
        self.text = word.text_of(self.element)
        self.mark = word.typed_mark(self.text)
        self.cell = next(self.element.iterancestors(f"{W}tc", f"{W}txbxContent", f"{W}body"), None)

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
    def is_caption(self) -> bool:
        """A short line such as "Achievements:", which belongs to the points after it."""
        return not self.is_point and (self.own_text.endswith(":") or self.words.total() < 8)


def _fits(fact: Counter[str], line: _Line) -> float:
    """Above 0 if the fact is in this line. More if the line says nothing else."""
    share = _share(fact, line.words)
    return share + _share(line.words, fact) / 2 if share >= FOUND else 0.0


@dataclass(eq=False)
class _Job:
    job: Experience
    title: _Line | None = None
    lines: list[_Line] = field(default_factory=list)  # Its points.


class _Places:
    """Where the facts of the profile are in the file."""

    def __init__(self, document: Any, profile: Profile) -> None:
        self.body = document.element.body
        self.profile = profile
        self.problems: list[LayoutProblem] = []
        self.home: dict[str, _Line] = {}  # The line of each fact.
        self.held: dict[_Line, list[str]] = {}  # The facts of each line.
        self._split_lines()
        self.lines = [_Line(e, n) for n, e in enumerate(word.paragraphs_in(self.body))]
        self.jobs = [_Job(job) for job in profile.experience]
        self._find_titles()
        self._find_points()
        self.summary = self._find_summary()
        self.headline = self._find_headline()

    def _split_lines(self) -> None:
        """Some files have a whole job in one paragraph, with a line break after each point."""
        facts = [_words(b.text) for job in self.profile.experience for b in job.bullets]
        facts += [_words(fact.text) for fact in self.profile.summary_facts]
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
        used: set[_Line] = set()
        after = -1
        for place in self.jobs:
            title, employer = _words(place.job.title), _words(place.job.employer)
            named = [n for n, line in enumerate(texts) if _share(employer, line.words) >= FOUND]
            found: list[tuple[float, _Line]] = []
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
            lines = self._lines_of(facts)
            all_words = sum(facts.values(), Counter[str]())
            if not lines or any(
                line in titles or (not line.is_point and _share(line.words, all_words) < WHOLE)
                for line in lines
            ):
                self._add_problem("points", place.job)
            place.lines = lines
        for place in self.jobs:
            if place.title and not self._has_same_years(place, place.title):
                self._add_problem("dates", place.job)

    def _keep(self, name: str, line: _Line) -> None:
        self.home[name] = line
        self.held.setdefault(line, []).append(name)

    def _lines_of(self, names: Iterable[str]) -> list[_Line]:
        found = {self.home[name] for name in names if name in self.home}
        return sorted(found, key=lambda line: line.number)

    def _has_same_years(self, place: _Job, title: _Line) -> bool:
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

    def _find_summary(self) -> list[_Line]:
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

    def _find_headline(self) -> _Line | None:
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


def _write(line: _Line, text: str) -> None:
    """Puts new words into a paragraph and keeps its look.

    The first words that stay the same are not touched, because they can be bold.
    """
    old = line.own_text
    if _is_same(old, text):
        return
    if old.isupper():
        text = text.upper()
    pairs = enumerate(zip(line.text[line.mark :], text, strict=False))
    same = next((n for n, (one, other) in pairs if one != other), min(len(old), len(text)))
    if same < len(text):
        same = text.rfind(" ", 0, same) + 1
    word.replace_text(line.element, line.mark + same, text[same:])


class _Writer:
    def __init__(self, document: Any, profile: Profile, today: date) -> None:
        self.places = _Places(document, profile)
        self.profile = profile
        self.base = base_resume(profile, today)

    def write(self, resume: TailoredResume) -> TailoredResume:
        """Returns the resume as it stands in the file."""
        places = self.places
        empty = {row for row in places.body.iter(f"{W}tr") if word.is_empty_row(row)}
        new = {part.experience_id: part.bullets for part in resume.experience}
        experience = []
        for place in places.jobs:
            bullets = new.get(place.job.id, [])
            if place.lines:
                bullets = self._write_points(place, bullets)
            experience.append(TailoredExperience(experience_id=place.job.id, bullets=bullets))
        written = resume.model_copy(
            update={
                "experience": experience,
                "headline": self._write_headline(resume.headline),
                "summary": self._write_summary(resume.summary),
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

    def _write_points(self, place: _Job, bullets: Sequence[CitedText]) -> list[CitedText]:
        """Returns them in the order of the file."""
        groups = self._groups(place)
        home = {name: n for n, (_, lines) in enumerate(groups) for line in lines
                for name in self.places.held[line]}  # fmt: skip
        texts: list[list[CitedText]] = [[] for _ in groups]
        for bullet in bullets:
            texts[next((home[s] for s in bullet.source_ids if s in home), 0)].append(bullet)
        written: list[CitedText] = []
        for (caption, lines), chosen in zip(groups, texts, strict=True):
            if chosen:
                written += self._fill(lines, chosen)
                continue
            for line in lines:
                word.remove(line.element, pictures_to=place.title and place.title.element)
            if caption is not None:
                word.remove(caption.element)
        return written

    def _groups(self, place: _Job) -> list[tuple[_Line | None, list[_Line]]]:
        """The points of a job, apart where a caption such as "Achievements:" stands between.

        Points that are not in the approved profile are removed from the file.
        """
        all_lines = self.places.lines
        titles = {other.title for other in self.places.jobs}

        def is_free(line: _Line) -> bool:
            return line not in self.places.held and line not in titles

        first, last = place.lines[0], place.lines[-1]
        before = first.number - 1
        while before >= 0 and is_free(all_lines[before]) and all_lines[before].cell is first.cell:
            if not all_lines[before].is_point:
                break
            before -= 1
        after = last.number + 1
        while after < len(all_lines) and is_free(all_lines[after]):
            if not all_lines[after].is_point or all_lines[after].cell is not last.cell:
                break
            after += 1
        above = all_lines[before] if before >= 0 else None
        has_caption = above is not None and is_free(above) and above.own_text.endswith(":")
        groups: list[tuple[_Line | None, list[_Line]]] = [(above if has_caption else None, [])]
        for line in all_lines[before + 1 : after]:
            lines = groups[-1][1]
            if line in place.lines:
                if lines and lines[-1].cell is not line.cell:
                    groups.append((None, [line]))
                else:
                    lines.append(line)
            elif not line.words or not is_free(line):
                continue
            elif line.is_caption and lines:
                groups.append((line, []))
            elif not line.is_caption:
                word.remove(line.element, pictures_to=first.element)
        return [group for group in groups if group[1]]

    def _fill(self, lines: list[_Line], chosen: list[CitedText]) -> list[CitedText]:
        held = self.places.held
        if not any(line.is_point for line in lines) and any(len(held[x]) > 1 for x in lines):
            return self._fill_sentences(lines, chosen)
        ends = sum(line.own_text.endswith(".") for line in lines) * 2 > len(lines)
        free = {line: word.take_content(line.element) for line in lines}
        first = word.take_content(lines[0].element)
        new: list[tuple[list[Any], str]] = []
        for item in chosen:
            source = next((h for s in item.source_ids if (h := self.places.home.get(s))), None)
            # A second point from the same line gets the look of the first one.
            content = free.pop(source, None) if source else None
            if content is None:
                content = deepcopy(first)
            text = sentence(item.text)
            new.append((content, text if ends or not text.endswith(".") else text[:-1]))
        slots = self._slots(lines, len(new))
        for slot, (content, text) in zip(slots, new, strict=True):
            word.put_content(slot, content)
            _write(_Line(slot, 0), text)
        return chosen

    def _slots(self, lines: list[_Line], count: int) -> list[Any]:
        """As many paragraphs as there are points. The last one often has more space below."""
        slots = [line.element for line in lines]
        spare = slots[count - 1 : -1] if count < len(slots) else []
        for element in spare:
            following = element.getnext()
            word.remove(element, pictures_to=slots[-1])
            if (
                following is not None
                and following.tag == f"{W}p"
                and following not in slots
                and following.find(f"{W}r") is None
            ):
                word.remove(following)  # An empty line between two points.
        slots = [slot for slot in slots if slot not in spare]
        while len(slots) < count:
            at = max(len(slots) - 2, 0)
            slots.insert(at + 1, word.copy_after(slots[at]))
        return slots

    def _fill_sentences(self, lines: list[_Line], chosen: list[CitedText]) -> list[CitedText]:
        """Dad wrote sentences and no points, so the new words are sentences too."""
        texts: dict[_Line, list[CitedText]] = {line: [] for line in lines}
        for item in chosen:
            homes = [self.places.home[s] for s in item.source_ids if s in self.places.home]
            line = next((home for home in homes if home in texts), lines[0])
            texts[line].append(item)
        kept = [line for line in lines if texts[line]]
        for line in lines:
            if texts[line]:
                _write(line, " ".join(sentence(item.text) for item in texts[line]))
            else:
                word.remove(line.element, pictures_to=kept[0].element)
        return [item for line in kept for item in texts[line]]

    # --- The rest -------------------------------------------------------------------------

    def _write_headline(self, headline: CitedText) -> CitedText:
        line = self.places.headline
        if line is None:  # Dad's file has no such line.
            return self.base.headline
        _write(line, clean(headline.text).rstrip("."))
        return headline

    def _write_summary(self, summary: list[CitedText]) -> list[CitedText]:
        lines = self.places.summary
        if not lines:
            return []
        if not summary:
            return self.base.summary
        if len(lines) > 1 or lines[0].is_point:
            return self._fill(lines, summary)
        _write(lines[0], " ".join(sentence(item.text) for item in summary))
        return summary

    def _write_skills(self, chosen: list[str]) -> list[str]:
        """Skills in one line, such as "Excel, SAP, Forklift", get a new order. None is lost."""
        names = {
            " ".join(_words(name)): skill.id
            for skill in self.profile.skills
            for name in (*skill.aliases, skill.name)
        }
        order = [*chosen, *(s.id for s in self.profile.skills if s.id not in chosen)]
        written: list[str] = []
        for line in self.places.lines:
            if line in self.places.held or line.element.getparent() is None:
                continue
            text = line.text[line.mark :]
            label = _LABEL.match(text)
            start = line.mark + (label.end() if label else 0)
            listed = line.text[start:].strip()
            parts = [part for part in _PARTS.split(listed.rstrip(".")) if part]
            ids = [names.get(" ".join(_words(part)), "") for part in parts]
            if len(parts) < 2 or not all(ids) or "\n" in listed or "\t" in listed:
                continue
            by_id = dict(zip(ids, parts, strict=True))
            wanted = [name for name in order if name in by_id]
            written += wanted
            if len(by_id) == len(parts) and wanted != ids:
                between = _PARTS.search(listed)
                gap = between[0] if between else ", "
                end = "." if listed.endswith(".") else ""
                word.replace_text(line.element, start, gap.join(by_id[n] for n in wanted) + end)
        rest = [skill.id for skill in self.profile.skills if skill.id not in written]
        return [*dict.fromkeys(written), *rest]


class OwnLayout:
    """Dad's own Word file as the place for a resume. ``LayoutError`` if it cannot be used."""

    def __init__(self, file: Path, text: str, profile: Profile, contact: ContactDetails) -> None:
        self.file = file
        self.pages: int | None = None  # How long Dad's own resume is, when Word has counted.
        self._data = file.read_bytes()
        self._profile = profile
        self._contact = contact
        places = _Places(self._open(), profile)
        problems = [*places.problems, *_other_contact(text, contact)]
        if problems:
            raise LayoutError(problems)
        #: Parts of the profile that the file does not have. They are not in new resumes.
        self.not_found = _not_found(text, profile)

    def _open(self) -> Any:
        from docx import Document  # Slow to load, so not when the app starts.

        document = Document(io.BytesIO(self._data))
        word.drop_history(document.element.body)
        relations = document.part.rels
        for name in [n for n, r in relations.items() if "/comments" in r.reltype.lower()]:
            relations.pop(name)
        return document

    def make(self, resume: TailoredResume, now: datetime) -> tuple[bytes, TailoredResume]:
        """The file, and the resume as it stands in it."""
        document = self._open()
        written = _Writer(document, self._profile, now.date()).write(resume)
        set_properties(document, self._contact, now)
        file = io.BytesIO()
        document.save(file)
        data = file.getvalue()
        self._check(data, written)
        return data, written

    def _check(self, data: bytes, written: TailoredResume) -> None:
        """Every new line and every job must be there. Otherwise the file is not used."""
        from docx import Document

        body = Document(io.BytesIO(data)).element.body
        lines = [" ".join(_ordered(word.text_of(p))) for p in word.paragraphs_in(body)]
        text = f" {' '.join(lines)} "
        for part, job in zip(written.experience, self._profile.experience, strict=True):
            wanted = [bullet.text for bullet in part.bullets]
            if any(f" {' '.join(_ordered(line))} " not in text for line in wanted):
                raise LayoutError([LayoutProblem(kind="points", name=clean(job.title))])
            found = _words(text)
            if min(_share(_words(name), found) for name in (job.title, job.employer)) < FOUND:
                raise LayoutError([LayoutProblem(kind="job", name=clean(job.title))])


def _ordered(text: str) -> list[str]:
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


def _not_found(text: str, profile: Profile) -> list[str]:
    words = _words(text)
    items: list[tuple[str, list[str]]] = [
        *((skill.name, [skill.name, *skill.aliases]) for skill in profile.skills),
        *((item.qualification, [item.qualification]) for item in profile.education),
        *((item.name, [item.name]) for item in profile.certifications),
        *((item.name, [item.name]) for item in profile.languages),
    ]
    return [
        clean(shown)
        for shown, names in items
        if not any(_share(_words(name), words) >= FOUND for name in names)
    ]

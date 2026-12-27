"""Puts single changes into a resume (SPEC.md Section 14.2).

The AI never returns a whole resume. It names lines and says why, and this code changes only
these lines. Whatever nobody named stays exactly as it was. Leaving something out is possible
only when Dad asks for it in his own words.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from jobhelper.shared.models import (
    ChangeReason,
    CitedText,
    Profile,
    TailoredExperience,
    TailoredResume,
    TailoredSection,
)
from jobhelper.shared.truth import fact_texts, parts_of, words_in

LONGEST_REASON = 300
Section = Literal["headline", "summary", "experience", "skills", "other"]

# Dad must have said one of these before a line may go. "Make it shorter" is not enough: nobody
# may take out a project only to save space.
_REMOVE = re.compile(
    r"\b(?:remov\w*|delet\w*|eras\w*|omit\w*|exclud\w*|skip\w*|drop\w*|without|get rid of|"
    r"leav\w* (?:\S+ ){0,8}?out|left out|tak\w* (?:\S+ ){0,8}?(?:out|off|away)|"
    r"cut(?!\S)(?! (?:it |this |that |them |everything )?(?:down|short))(?: \S+){0,8}|"
    r"(?:do not|don't|not) (?:mention|include|need|want|show)\w*|no longer)\b"
)
_SHORTEN = re.compile(
    r"\b(?:short\w*|trim\w*|brief\w*|concise\w*|cut\w*|condens\w*|less detail\w*|fewer words|"
    r"simpl\w*|reduc\w*)\b"
)
# "Remove the last one" names a line without any of its words.
_POINTS_AT = words_in(
    "first second third fourth fifth sixth seventh eighth ninth tenth last this that it these "
    "those them one both all top bottom"
)
_SAYS_NOTHING = words_in(
    "a an the and or of in on at to from for with my me i is are was were please can could you "
    "point points line lines part remove delete out leave take cut drop resume cv letter about job "
    "not do don't want need include mention project projects"
)


def plain(text: str) -> str:
    """For comparing words: small letters, single spaces and simple quotes."""
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    return " ".join(re.sub(r"[\"\u201c\u201d]", "", text).split()).casefold()


def is_quote(quote: str, texts: Iterable[str]) -> bool:
    """Whether somebody really wrote this, word for word."""
    wanted = plain(quote).strip(" .,!?")
    return bool(wanted) and any(
        re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", plain(text)) for text in texts
    )


_JOIN = re.compile(r"\b(?:combin\w*|merg\w*|join\w*|together|into one)\b")


def asked_to_join(quote: str, said: Iterable[str]) -> bool:
    return bool(_JOIN.search(plain(quote))) and is_quote(quote, said)


def asked_to_shorten(quote: str, said: Iterable[str]) -> bool:
    words = plain(quote)
    return bool(_SHORTEN.search(words) or _REMOVE.search(words)) and is_quote(quote, said)


def asked_to_remove(quote: str, said: Iterable[str], line: str, about: str) -> bool:
    """Whether Dad really wants this line out. ``about`` is the job that it belongs to."""
    words = plain(quote)
    if not _REMOVE.search(words) or not is_quote(quote, said):
        return False
    named = words_in(words) - _SAYS_NOTHING
    is_pointed_at = bool(named & _POINTS_AT) or any(word.isdigit() for word in named)
    return is_pointed_at or bool(named & (words_in(line) | words_in(about)))


@dataclass
class Sheet:
    """A resume whose lines keep their names while they are moved, added or taken out."""

    resume: TailoredResume
    profile: Profile
    lines: dict[str, CitedText] = field(default_factory=dict)
    lists: dict[str, list[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        resume = self.resume
        self.lines["headline"] = resume.headline
        for place, lines in (
            ("summary", resume.summary),
            *((part.experience_id, part.bullets) for part in resume.experience),
            *((part.section_id, part.lines) for part in resume.other_sections),
        ):
            names = [f"{place}_{n}" for n in range(1, len(lines) + 1)]
            self.lists[place] = names
            self.lines.update(zip(names, lines, strict=True))
        self.lists["skills"] = list(resume.skill_ids)

    def place_of(self, line_id: str) -> str | None:
        return next((place for place, names in self.lists.items() if line_id in names), None)

    def job_of(self, line_id: str) -> str | None:
        """The owner of the facts that this line may use. ``None`` for the whole profile."""
        place = self.place_of(line_id)
        return None if place in (None, "summary", "skills") else place

    def section_of(self, place: str | None) -> Section:
        if place is None:
            return "headline"
        if place == "summary":
            return "summary"
        if place == "skills":
            return "skills"
        jobs = {job.id for job in self.profile.experience}
        return "experience" if place in jobs else "other"

    def main_fact(self, line_id: str) -> str | None:
        """The fact that this line stands for. A reason is saved for this ID."""
        line = self.lines.get(line_id)
        if line is None:
            return line_id
        if line_id == "headline":
            return None
        return line.source_ids[0]

    def move_first(self, place: str, first: Sequence[str]) -> bool:
        names = self.lists.get(place, [])
        wanted = [name for name in dict.fromkeys(first) if name in names]
        new = [*wanted, *(name for name in names if name not in wanted)]
        if new == names:
            return False
        self.lists[place] = new
        return True

    def add(self, place: str, line_id: str, line: CitedText) -> None:
        """At the end, or at its own place if it is one of Dad's points that was left out."""
        self.lines[line_id] = line
        names = self.lists[place]
        facts = self.profile.summary_facts if place == "summary" else parts_of(self.profile)[place]
        order = [fact.id for fact in facts]
        main = line.source_ids[0]
        earlier = order[: order.index(main)] if main in order else []
        spots = [n for n, name in enumerate(names, 1) if self.lines[name].source_ids[0] in earlier]
        at = max(spots, default=0) if main in order else len(names)
        names.insert(at, line_id)

    def take_out(self, line_id: str) -> None:
        place = self.place_of(line_id)
        if place is not None:
            self.lists[place].remove(line_id)

    def finished(self) -> TailoredResume:
        def lines(place: str) -> list[CitedText]:
            return [self.lines[name] for name in self.lists[place]]

        return self.resume.model_copy(
            update={
                "headline": self.lines["headline"],
                "summary": lines("summary"),
                "experience": [
                    TailoredExperience(
                        experience_id=part.experience_id, bullets=lines(part.experience_id)
                    )
                    for part in self.resume.experience
                ],
                "skill_ids": list(self.lists["skills"]),
                "other_sections": [
                    TailoredSection(section_id=part.section_id, lines=lines(part.section_id))
                    for part in self.resume.other_sections
                ],
            }
        )

    def shown(self) -> list[dict[str, Any]]:
        """What the AI sees: every line with its name, under the heading where it stands."""
        facts = fact_texts(self.profile)
        parts: list[dict[str, Any]] = [
            {"list_id": "headline", "lines": [self._line("headline")]},
            {"list_id": "summary", "lines": self._lines("summary")},
        ]
        for place in self.lists:
            if self.section_of(place) in ("experience", "other"):
                parts.append({"list_id": place, "about": facts[place], "lines": self._lines(place)})
        skills = [{"skill_id": name, "text": facts[name]} for name in self.lists["skills"]]
        return [*parts, {"list_id": "skills", "lines": skills}]

    def _lines(self, place: str) -> list[dict[str, Any]]:
        return [self._line(name) for name in self.lists[place]]

    def _line(self, name: str) -> dict[str, Any]:
        line = self.lines[name]
        return {"line_id": name, "text": line.text, "source_ids": line.source_ids}


def reason_for(
    sheet: Sheet, place: str | None, target: str | None, why: str, requirement: str | None
) -> ChangeReason:
    return ChangeReason(
        section=sheet.section_of(place),
        target_id=target,
        reason=" ".join(why.split())[:LONGEST_REASON],
        requirement=requirement,
    )


def with_reasons(old: Sequence[ChangeReason], new: Sequence[ChangeReason]) -> list[ChangeReason]:
    """The newest reason for the same line counts."""
    replaced = {(reason.section, reason.target_id) for reason in new}
    return [*(r for r in old if (r.section, r.target_id) not in replaced), *new]

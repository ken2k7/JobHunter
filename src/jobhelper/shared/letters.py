"""Cover letters: only sentences that a fact supports, and no gaps to fill in (SPEC.md 14.6).

A sentence cites the facts behind it, like a line of the resume. ``JOB`` is the posting. It
supports what the letter says about the job, and never something about Dad.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from jobhelper.shared.answers import ChangeLetterAnswer, LetterAnswer
from jobhelper.shared.models import (
    CitedText,
    ContactDetails,
    CoverLetter,
    Profile,
    TailoredResume,
)
from jobhelper.shared.truth import Line, check_line, fact_texts, lines_of, words_in
from jobhelper.shared.writing import Ask, true_lines

JOB = "JOB"
WORK = "WORK"  # The right to work that Dad has saved in his preferences.
HIM = "HIM"  # What Dad has written in the chat.
GREETING = "Dear Hiring Manager,"
NOT_NAMED = "Company not named"
FEWEST_OWN = 2  # Sentences about Dad. With fewer, it is not a letter that helps him.

# Something that a person would have to fill in first.
_TO_FILL_IN = re.compile(r"\[[^\]]*\]|<[^>]*>|\{[^}]*\}|_{3,}|\b[Xx]{2,}\b|\.{4,}")
_ABOUT_HIM = re.compile(r"\b(?:I|my|me|mine|myself)\b")
# These say what he wants, not what he is or has done. They need no fact.
_WISHES = re.compile(
    r"\bI(?:'m| am) (?:writing|applying|interested|keen|happy|pleased|glad|grateful)\b"
    r"|\bI(?:'d| would) (?:like|welcome|be (?:happy|glad|pleased|grateful)|appreciate|value)\b"
    r"|\bI (?:look forward|hope|wish|thank you)\b|\bI(?:'ve| have) (?:attached|enclosed)\b"
    r"|\bmy (?:resume|cv|application|interest|letter|attention)\b|\b(?:for|to|with|contact) me\b"
    r"|\b(?:meet|speak|talk|discuss)\b[^.]*\b(?:my|I)\b",
    re.IGNORECASE,
)
_GREETING_WORDS = words_in(
    "dear hiring manager sir madam sirs team recruitment recruiter hr human resources to whom it "
    "may concern and or the mr mrs ms dr department"
)
_CLOSING = re.compile(
    r"\b(?:look forward|welcome the|thank you|discuss|interview)\b", re.IGNORECASE
)


def job_text(title: str, company: str | None, location: str | None) -> str:
    text = f"{title} at {company}" if company and company != NOT_NAMED else title
    return f"{text} in {location}" if location else text


class Letters:
    """The facts and the rules for the letter to one employer."""

    def __init__(
        self,
        profile: Profile,
        title: str,
        company: str | None,
        location: str | None,
        posting: str,
        work_authorization: str = "",
        said: Sequence[str] = (),
        contact: ContactDetails | None = None,
    ) -> None:
        self.profile = profile
        self.title = title
        self.job = job_text(title, company, location)
        self.posting = posting
        self.contact = contact
        self._facts = fact_texts(profile)
        if work_authorization.strip():
            self._facts[WORK] = work_authorization
        if said:
            self._facts[HIM] = "\n".join(said)
        #: With the whole posting, for the AI and for sentences that are only about the job.
        self.facts = {**self._facts, JOB: f"{self.job}. {posting}"}

    def problem(self, line: Line) -> str:
        """Why this sentence may not be used. Empty if it may."""
        if _TO_FILL_IN.search(line.text):
            return "It has a gap that somebody would have to fill in"
        is_about_him = bool(_ABOUT_HIM.search(_WISHES.sub(" ", line.text)))
        own = [source for source in line.source_ids if source != JOB]
        if is_about_him and not own:
            return "It says something about the person, but it cites no fact about them"
        facts = {**self._facts, JOB: self.job} if own else self.facts
        sources = line.source_ids or (JOB,)
        checked = Line(line.id, line.text, tuple(sources), None)
        problems = check_line(checked, self.profile, self.contact, facts)
        return "; ".join(problem.detail for problem in problems)

    def greeting(self, text: str) -> str:
        """A name only if the posting says it."""
        text = " ".join(text.split()).rstrip(",.") + ","
        unknown = words_in(text) - _GREETING_WORDS - words_in(self.facts[JOB])
        is_good = text.lower().startswith(("dear", "to whom")) and not unknown
        return text if is_good and len(text) <= 80 and not _TO_FILL_IN.search(text) else GREETING

    async def checked(
        self, ask: Ask, letter: CoverLetter, known: CoverLetter | None = None
    ) -> CoverLetter | None:
        """Only the sentences that passed. ``None`` if too little is left for a letter.

        ``known`` is the letter before. Its sentences have passed already.
        """
        before = {line.text for part in known.paragraphs for line in part} if known else set()
        lines = letter_lines(letter)
        new = [line for line in lines if line.text not in before]
        good, _ = await true_lines(ask, new, self.facts, self.problem, check="verify_letter")
        kept = {line.id: line for line in lines if line.text in before} | good
        return self.finished(letter, kept)

    def rechecked(self, letter: CoverLetter) -> CoverLetter | None:
        """The second check, on Dad's laptop, where the contact details are known."""
        kept = {line.id: line for line in letter_lines(letter) if not self.problem(line)}
        return self.finished(letter, kept)

    def finished(self, letter: CoverLetter, kept: dict[str, Line]) -> CoverLetter | None:
        parts = []
        for number, paragraph in enumerate(letter.paragraphs, start=1):
            names = [f"L{number}_{n}" for n in range(1, len(paragraph) + 1)]
            parts.append(
                [
                    CitedText(text=kept[name].text, source_ids=list(kept[name].source_ids) or [JOB])
                    for name in names
                    if name in kept
                ]
            )
        parts = [part for part in parts if part]
        about_him = [s for part in parts for s in part if set(s.source_ids) - {JOB}]
        if len(about_him) < FEWEST_OWN:
            return None
        if not words_in(self.title) <= words_in(" ".join(line.text for line in parts[0])):
            opening = f"I am writing to apply for the position of {self.job}."
            parts.insert(0, [CitedText(text=opening, source_ids=[JOB])])
        if not _CLOSING.search(" ".join(line.text for line in parts[-1])):
            closing = (
                "Thank you for your time. I would welcome the chance to talk with you about "
                "this position."
            )
            parts.append([CitedText(text=closing, source_ids=[JOB])])
        return CoverLetter(greeting=self.greeting(letter.greeting), paragraphs=parts)

    # --- Asking -----------------------------------------------------------------------

    def _data(self, resume: TailoredResume, about_company: str) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "resume": [line.text for line in lines_of(resume)],
            "posting": {"job": self.job, "text": self.posting},
            "work_authorization": self._facts.get(WORK, "Not stated"),
            "company_notes": about_company or "Nothing is known",
        }

    async def write(
        self, ask: Ask, resume: TailoredResume, about_company: str
    ) -> CoverLetter | None:
        answer = await ask("write_letter", LetterAnswer, **self._data(resume, about_company))
        return await self.checked(ask, answer.letter) if answer else None

    async def change(
        self,
        ask: Ask,
        resume: TailoredResume,
        about_company: str,
        letter: CoverLetter,
        conversation: str,
        wish: str,
    ) -> tuple[CoverLetter | None, str]:
        """The new letter, and what could not be done."""
        answer = await ask(
            "change_letter",
            ChangeLetterAnswer,
            **self._data(resume, about_company),
            letter=letter,
            conversation=conversation,
            wish=wish,
        )
        if answer is None:
            return None, ""
        return await self.checked(ask, answer.letter, letter), " ".join(answer.not_done.split())


def letter_lines(letter: CoverLetter) -> list[Line]:
    return [
        Line(f"L{number}_{n}", " ".join(cited.text.split()), tuple(cited.source_ids))
        for number, paragraph in enumerate(letter.paragraphs, start=1)
        for n, cited in enumerate(paragraph, start=1)
    ]


def letter_text(letter: CoverLetter) -> str:
    paragraphs = [" ".join(line.text for line in part) for part in letter.paragraphs]
    return "\n\n".join([letter.greeting, *paragraphs])

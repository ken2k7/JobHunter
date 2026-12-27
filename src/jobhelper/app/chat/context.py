"""What a chat knows (SPEC.md Section 18.2).

Everything about the job goes with every question: the whole posting, the exact words of both files
as they are on the disk, Dad's own resume, his profile and what was said before. Something is
shortened only when it is far longer than usual, and then the AI is told so.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from jobhelper.app.chat.checks import hide_contact_details, shorten_posting
from jobhelper.app.documents.changes import ResumeChange
from jobhelper.app.documents.notes import MATCHES
from jobhelper.shared.engines.base import ChatImage, ChatRequest, ChatTurn
from jobhelper.shared.engines.prompts import as_data, render
from jobhelper.shared.models import ContactDetails, Fit, Profile
from jobhelper.shared.privacy import assert_safe_to_send
from jobhelper.shared.truth import fact_texts

INPUT_LETTERS = 200_000  # About 50,000 tokens. A usual job with a long chat needs a quarter.
KNOWN_LETTERS = 150_000  # The rest is always there for what was said before.
RECENT_MESSAGES = 20  # These stay whole for as long as possible.
SHORT_ANSWER = 300
CUT = " (The rest is left out.)"
_MOST = {
    "job": 8_000,
    "posting": 50_000,
    "company": 8_000,
    "resume": 30_000,
    "cover_letter": 12_000,
    "changes": 20_000,
    "own_resume": 30_000,
    "profile": 40_000,
    "notes": 12_000,
    "resumes": 110_000,
}
_EMPLOYERS_WORDS = ("posting", "company")


@dataclass(frozen=True)
class JobFacts:
    title: str
    company: str
    location: str
    status: str
    fit: Fit
    posting: str
    about: str  # The notes about the company and the position.
    asked_for: str  # What Dad wrote for the search that found it.
    resume: str  # The exact words of the file.
    letter: str
    changes: Sequence[ResumeChange]  # Between his own resume and this one.
    own_resume: str
    profile: Profile  # The newest one that he approved.
    work_authorization: str
    note: str


@dataclass(frozen=True)
class OneResume:
    """A job in the chat for several resumes."""

    title: str
    company: str
    location: str
    gaps: Sequence[str]
    resume: str


@dataclass(frozen=True)
class SharedFacts:
    jobs: Sequence[OneResume]
    own_resume: str
    profile: Profile


def job_request(
    facts: JobFacts,
    question: str,
    image: ChatImage | None,
    history: Sequence[ChatTurn],
    contact: ContactDetails | None,
) -> ChatRequest:
    """Only this job goes in."""
    sections = {
        "job": _job(facts),
        "posting": facts.posting,
        "company": facts.about,
        "resume": facts.resume,
        "cover_letter": facts.letter or "There is no cover letter for this job yet.",
        "changes": "\n".join(change_text(change) for change in facts.changes),
        "own_resume": facts.own_resume,
        "profile": _profile(facts.profile, facts.work_authorization),
        "notes": facts.note,
    }
    return _request("chat", sections, question, image, history, contact)


def shared_request(
    facts: SharedFacts,
    question: str,
    history: Sequence[ChatTurn],
    contact: ContactDetails | None,
) -> ChatRequest:
    """For the chat that changes several resumes in the same way."""
    each = _MOST["resumes"] // max(len(facts.jobs), 1)
    resumes = "\n\n".join(
        _cut(
            "\n".join(
                [
                    f"### {number}. {job.title} at {job.company}, {job.location or 'no place'}",
                    *_list("What may be missing for this job", job.gaps),
                    job.resume,
                ]
            ),
            each - 2,
        )
        for number, job in enumerate(facts.jobs, start=1)
    )
    sections = {
        "resumes": resumes,
        "own_resume": facts.own_resume,
        "profile": _profile(facts.profile, ""),
    }
    return _request("chat_together", sections, question, None, history, contact)


def _request(
    prompt: str,
    sections: dict[str, str],
    question: str,
    image: ChatImage | None,
    history: Sequence[ChatTurn],
    contact: ContactDetails | None,
) -> ChatRequest:
    """The last privacy check is right before the call."""
    question = hide_contact_details(question, contact)
    known: dict[str, str] = {}
    left = KNOWN_LETTERS
    for name, text in sections.items():
        if name == "posting":  # The employer's own address belongs to it.
            text = shorten_posting(text, min(_MOST[name], left))
        else:
            text = _cut(hide_contact_details(text, contact), min(_MOST[name], left))
        if text.strip():
            known[name] = text
            left -= len(text)
    room = INPUT_LETTERS - (KNOWN_LETTERS - left) - len(question)
    turns = remembered([_safe(turn, contact) for turn in history], room)
    assert_safe_to_send(
        {**known, "text": question, "messages": [turn.text for turn in turns]},
        contact,
        employer_fields=_EMPLOYERS_WORDS,
    )
    data = "\n\n".join(f"<{name}>\n{as_data(text)}\n</{name}>" for name, text in known.items())
    return ChatRequest(
        system=render(prompt),
        turns=[
            ChatTurn(role="user", text=data),
            *turns,
            ChatTurn(role="user", text=question or "Please look at this picture."),
        ],
        image=image,
    )


# --- What was said before -----------------------------------------------------------------


def _safe(turn: ChatTurn, contact: ContactDetails | None) -> ChatTurn:
    return ChatTurn(role=turn.role, text=hide_contact_details(turn.text, contact))


def remembered(turns: Sequence[ChatTurn], room: int) -> list[ChatTurn]:
    """The whole chat if there is room.

    Otherwise the oldest answers become short first, and then go. What Dad said himself stays the
    longest, because his later wishes build on it.
    """
    kept: list[ChatTurn | None] = list(turns)
    left = room - sum(len(turn.text) for turn in turns)
    if left >= 0:
        return list(turns)
    for number, turn in enumerate(turns[:-RECENT_MESSAGES]):
        if left < 0 and turn.role == "assistant" and len(turn.text) > SHORT_ANSWER + len(CUT):
            kept[number] = short = ChatTurn(role=turn.role, text=_cut(turn.text, SHORT_ANSWER))
            left += len(turn.text) - len(short.text)
    for role in ("assistant", "user"):
        for number, now in enumerate(kept):
            if left < 0 and now is not None and now.role == role:
                kept[number] = None
                left += len(now.text)
    return [turn for turn in kept if turn is not None]


def conversation(turns: Sequence[ChatTurn], question: str, room: int) -> str:
    """The chat as one text, for the step that changes a file."""
    who = {"user": "He", "assistant": "You"}
    said = [f"{who[turn.role]}: {turn.text}" for turn in remembered(turns, room - len(question))]
    return "\n\n".join([*said, f"He: {question}"])


# --- The parts ----------------------------------------------------------------------------


def _cut(text: str, room: int) -> str:
    return text if len(text) <= room else text[: max(room - len(CUT), 0)] + CUT


def _list(title: str, items: Sequence[str]) -> list[str]:
    return [f"{title}:", *(f"- {item}" for item in items)] if items else []


def _job(facts: JobFacts) -> str:
    wanted = [f"He wrote for this search: {facts.asked_for}"] if facts.asked_for else []
    return "\n".join(
        [
            f"Job: {facts.title}",
            f"Company: {facts.company}",
            f"Location: {facts.location or 'not stated'}",
            f"His application status: {facts.status}",
            f"Match: {MATCHES[facts.fit.label]} ({facts.fit.score} of 100 points)",
            *_list("Why it fits", facts.fit.reasons),
            *_list("What may be missing", facts.fit.gaps),
            *_list("Check before applying", facts.fit.check_first),
            *wanted,
        ]
    )


def _profile(profile: Profile, work_authorization: str) -> str:
    facts = [f"- {text}" for text in fact_texts(profile).values()]
    work = [f"- Right to work: {work_authorization}"] if work_authorization else []
    return "\n".join([*facts, *work])


def change_text(change: ResumeChange) -> str:
    """One change in a line, for the memory of the AI."""
    before, after = " / ".join(change.before), " / ".join(change.after)
    words = f'"{before}" became "{after}"' if before and after else f'"{before or after}"'
    parts = [f"- {change.what}", words if before or after else "", change.why or ""]
    return ". ".join(part.strip(" .") for part in parts if part) + "."

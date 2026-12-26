"""What the chat may know about one job, in the order of SPEC.md Section 18.2."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from jobhelper.app.chat.checks import hide_contact_details, shorten_posting
from jobhelper.app.documents.notes import MATCHES
from jobhelper.shared.engines.base import ChatImage, ChatRequest, ChatTurn
from jobhelper.shared.engines.prompts import as_data, render
from jobhelper.shared.models import ContactDetails, Fit, Profile, TailoredResume
from jobhelper.shared.privacy import assert_safe_to_send
from jobhelper.shared.truth import fact_texts, words_in

INPUT_LETTERS = 40_000  # About 10,000 tokens.
POSTING_LETTERS = 16_000
FACTS_LETTERS = 8_000
RECENT_MESSAGES = 20


@dataclass(frozen=True)
class ChatFacts:
    title: str
    company: str
    location: str
    status: str
    fit: Fit
    posting: str
    resume: TailoredResume
    resume_profile: Profile  # The version that the resume was made from.
    profile: Profile  # The newest one that Dad approved.
    note: str


def build_request(
    facts: ChatFacts,
    question: str,
    image: ChatImage | None,
    recent: Sequence[ChatTurn],
    contact: ContactDetails | None,
) -> ChatRequest:
    """Only this job goes in. The last check is right before the call."""
    question = hide_contact_details(question, contact)
    sections = [("job", _job(facts))]
    left = INPUT_LETTERS - len(question) - len(sections[0][1])
    for name, text, most in (
        ("posting", facts.posting, POSTING_LETTERS),
        ("resume", _resume(facts), left),
        ("profile", _facts(facts, question), left),
        ("notes", hide_contact_details(facts.note, contact), left),
    ):
        room = min(most, left)
        text = shorten_posting(text, room) if name == "posting" else text[: max(room, 0)]
        if text.strip():
            sections.append((name, text))
            left -= len(text)
    messages: list[ChatTurn] = []
    for turn in reversed(recent[-RECENT_MESSAGES:]):
        safe = hide_contact_details(turn.text, contact)
        if len(safe) > left:
            break
        messages.insert(0, ChatTurn(role=turn.role, text=safe))
        left -= len(safe)
    assert_safe_to_send(
        {**dict(sections), "text": question, "messages": [turn.text for turn in messages]},
        contact,
        employer_fields=("posting",),
    )
    known = "\n\n".join(f"<{name}>\n{as_data(text)}\n</{name}>" for name, text in sections)
    return ChatRequest(
        system=render("chat"),
        turns=[
            ChatTurn(role="user", text=known),
            *messages,
            ChatTurn(role="user", text=question or "Please look at this picture."),
        ],
        image=image,
    )


def _list(title: str, items: Sequence[str]) -> list[str]:
    return [f"{title}:", *(f"- {item}" for item in items)] if items else []


def _job(facts: ChatFacts) -> str:
    return "\n".join(
        [
            f"Job: {facts.title}",
            f"Company: {facts.company}",
            f"Location: {facts.location or 'not stated'}",
            f"His application status: {facts.status}",
            f"Match: {MATCHES[facts.fit.label]}",
            *_list("Why it fits", facts.fit.reasons),
            *_list("What may be missing", facts.fit.gaps),
            *_list("Check before applying", facts.fit.check_first),
        ]
    )


def _resume(facts: ChatFacts) -> str:
    resume, texts = facts.resume, fact_texts(facts.resume_profile)
    lines = [resume.headline.text, *(line.text for line in resume.summary)]
    for job in resume.experience:
        lines += _list(texts[job.experience_id], [bullet.text for bullet in job.bullets])
    for title, ids in (
        ("Skills", resume.skill_ids),
        ("Education", resume.education_ids),
        ("Certificates", resume.certification_ids),
        ("Languages", resume.language_ids),
    ):
        lines += _list(title, [texts[number] for number in ids if number in texts])
    return "\n".join(lines)


def _facts(facts: ChatFacts, question: str) -> str:
    """The whole profile if there is room. Otherwise what fits the question and the job best."""
    texts = list(fact_texts(facts.profile).values())
    if sum(len(text) + 3 for text in texts) > FACTS_LETTERS:
        asked, posting = words_in(question), words_in(facts.posting)

        def value(text: str) -> tuple[int, int]:
            words = words_in(text)
            return len(words & asked), len(words & posting)

        left = FACTS_LETTERS
        chosen = set()
        for number in sorted(range(len(texts)), key=lambda n: value(texts[n]), reverse=True):
            if len(texts[number]) + 3 <= left:
                chosen.add(number)
                left -= len(texts[number]) + 3
        texts = [text for number, text in enumerate(texts) if number in chosen]
    return "\n".join(f"- {text}" for text in texts)

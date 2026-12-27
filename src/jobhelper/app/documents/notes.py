"""Creates Notes.docx and Batch summary.docx (SPEC.md Section 14.5)."""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from jobhelper.app.documents.changes import ResumeChange
from jobhelper.app.documents.resume import DASH, MONTHS, TEMPLATE, clean, sentence
from jobhelper.shared.models import Fit, FitLabel, JobNotes, SourceFailure, Verification
from jobhelper.shared.paths import resource_folder

MATCHES: dict[FitLabel, str] = {
    "strong": "Strong match",
    "good": "Good match",
    "stretch": "Stretch",
}
CHECK_OPEN = "Check that this job is still open before you apply."
LINES_ON_A_PAGE = 46
LETTERS_ON_A_LINE = 92


@dataclass(frozen=True)
class NoteFacts:
    company: str
    title: str
    location: str | None
    posting_url: str
    apply_url: str | None
    verification: Verification
    fit: Fit
    notes: JobNotes
    changes: Sequence[ResumeChange]


@dataclass(frozen=True)
class SummaryJob:
    position: int
    company: str
    title: str
    location: str | None
    posting_url: str
    fit: Fit
    verification: Verification


@dataclass(frozen=True)
class SummaryFacts:
    title: str
    asked_at: datetime
    instructions: str
    summary: str
    jobs: Sequence[SummaryJob]
    failed_sources: Sequence[SourceFailure]
    warnings: Sequence[str]


class _Page:
    """A plain document with the styles of the resume template."""

    def __init__(self, title: str) -> None:
        from docx import Document  # Slow to load, so not when the app starts.

        self._document: Any = Document(str(resource_folder("templates") / TEMPLATE))
        body = self._document.element.body
        for paragraph in list(self._document.paragraphs):
            body.remove(paragraph._p)
        self._title = clean(title)
        self.line(title, "Title")

    def line(self, text: str, style: str = "Normal") -> None:
        if text := clean(text):
            self._document.add_paragraph(text, style)

    def heading(self, text: str) -> None:
        self.line(text, "Heading 1")

    def points(self, texts: Iterable[str]) -> None:
        for text in texts:
            self.line(text, "List Bullet")

    def link(self, label: str, url: str, style: str = "List Bullet") -> None:
        """A link that can be clicked. The addresses were checked to be normal web links."""
        from docx.opc.constants import RELATIONSHIP_TYPE
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import RGBColor

        paragraph = self._document.add_paragraph(style=style)
        run = paragraph.add_run(clean(label))
        run.font.underline = True
        run.font.color.rgb = RGBColor(0x0B, 0x61, 0x53)
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), self._document.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, True))
        paragraph._p.append(link)
        link.append(run._r)

    def finished(self, now: datetime) -> bytes:
        properties = self._document.core_properties
        properties.title = self._title[:255]
        properties.author = properties.last_modified_by = "Job Helper"
        properties.created = properties.modified = now
        file = io.BytesIO()
        self._document.save(file)
        return file.getvalue()


def things_to_check(fit: Fit, verification: Verification) -> list[str]:
    """What Dad should know before he applies. This is never shortened."""
    unsure = [CHECK_OPEN] if verification.state != "confirmed_open" else []
    # The search can say the same thing in other words.
    known = [text for text in fit.check_first if not (unsure and "still open" in text.lower())]
    return [*unsure, *known, *(f"May be missing: {text}" for text in fit.gaps)]


def _lines(texts: Iterable[str]) -> int:
    return sum(1 + len(text) // LETTERS_ON_A_LINE for text in texts)


def _change_lines(changes: Sequence[ResumeChange]) -> list[str]:
    lines = []
    for change in changes:
        # Without its own text, "Moved this up" would not say what was moved.
        text = "" if change.kind == "highlighted" else " ".join([*change.after] or change.before)
        what = f"{change.what}: {text}" if text else f"{change.what}."
        lines.append(f"{sentence(what)} {change.why}" if change.why else sentence(what))
    return lines


def make_notes(facts: NoteFacts, now: datetime) -> bytes:
    place = ", ".join(clean(part) for part in (facts.company, facts.location) if clean(part))
    about = [clean(facts.notes.company), clean(facts.notes.position)]
    reasons = [clean(text) for text in facts.fit.reasons]
    checks = things_to_check(facts.fit, facts.verification)
    changes = _change_lines(facts.changes)
    sources = list(facts.notes.sources)
    # One page where possible. Only the changes and the sources get shorter, because the app
    # shows them too. Six headings with their space take about 13 lines.
    room = LINES_ON_A_PAGE - 13 - _lines([place, *about, *reasons, *checks]) - 2
    while len(sources) > 1 and _lines(changes) + len(sources) > room:
        sources.pop()
    kept = len(changes)
    while kept > 2 and _lines(changes[:kept]) + len(sources) > room:
        kept -= 1
    if kept < len(changes):
        left = len(changes) - kept
        also = "1 more change" if left == 1 else f"{left} more changes"
        changes = [*changes[:kept], f"You can see {also} in Job Helper."]

    page = _Page(facts.title)
    page.line(place)
    page.line(MATCHES[facts.fit.label], "Subtitle")
    page.heading("About the company")
    page.line(about[0])
    page.heading("About the position")
    page.line(about[1])
    page.heading("Why it fits")
    page.points(reasons)
    page.heading("Check before applying")
    page.points(checks or ["Nothing special was found. Read the posting once more."])
    page.heading("What changed in your resume")
    page.points(changes or ["Nothing. This is your own resume."])
    page.heading("Links")
    page.link("Job posting", facts.posting_url)
    if facts.apply_url and facts.apply_url != facts.posting_url:
        page.link("Application page", facts.apply_url)
    for source in sources:
        page.link(source.title, source.url)
    return page.finished(now)


def make_batch_summary(facts: SummaryFacts, now: datetime) -> bytes:
    asked = facts.asked_at.astimezone()
    page = _Page(facts.title)
    page.line(f"Search of {asked.day} {MONTHS[asked.month - 1]} {asked.year}")
    if facts.instructions:
        page.line(f"You asked for: {facts.instructions}")
    page.line(facts.summary)
    page.heading("Jobs")
    for job in facts.jobs:
        page.line(f"{job.position}. {job.title}", "Heading 2")
        page.line(
            ", ".join(clean(part) for part in (job.company, job.location) if clean(part)),
            "Place and dates",
        )
        reason = sentence(job.fit.reasons[0]) if job.fit.reasons else ""
        page.line(f"{MATCHES[job.fit.label]}. {reason}")
        page.points(things_to_check(job.fit.model_copy(update={"gaps": []}), job.verification))
        page.link("Job posting", job.posting_url, "Normal")
    notices = [
        *facts.warnings,
        *(f"{source.source} {DASH} {source.reason}" for source in facts.failed_sources),
    ]
    if notices:
        page.heading("Good to know")
        page.points(notices)
    return page.finished(now)

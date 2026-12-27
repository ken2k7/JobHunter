"""Creates a cover letter as a Word file (SPEC.md Section 14.6).

The letter itself has no contact details. The app adds everything that a letter needs around the
text here, on Dad's laptop, so there is nothing left for him to fill in. What he has not saved is
left out, and never becomes a gap.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from jobhelper.app.documents.resume import DASH, MONTHS, clean, contact_lines
from jobhelper.shared.letters import NOT_NAMED
from jobhelper.shared.models import ContactDetails, CoverLetter

FONT = "Calibri"
SIZE = 11.0
SMALLEST, LARGEST = 10.0, 12.0  # A letter outside of this is hard to read, or looks like a poster.


@dataclass(frozen=True)
class Look:
    """The letters of Dad's own resume, so that both files look like one application."""

    font: str = FONT
    size: float = SIZE


@dataclass(frozen=True)
class LetterFacts:
    letter: CoverLetter
    title: str
    company: str
    location: str | None


def look_of(data: bytes) -> Look:
    """The font and the size of most letters in a Word file."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(data))
    fonts: Counter[str] = Counter()
    sizes: Counter[float] = Counter()
    usual_font, usual_size = _defaults(document)
    for element in document.element.body.iter(qn("w:p")):
        paragraph = Paragraph(element, document._body)
        styles = []
        style: Any = paragraph.style
        while style is not None:
            styles.append(style.font)
            style = style.base_style
        for run in paragraph.runs:
            letters = len(run.text.strip())
            looks = [run.font, *styles]
            fonts[next((f.name for f in looks if f.name), usual_font)] += letters
            size = next((f.size.pt for f in looks if f.size), usual_size)
            sizes[size] += letters
    font = max(fonts, key=lambda name: fonts[name], default=FONT)
    size = max(sizes, key=lambda number: sizes[number], default=SIZE)
    return Look(font or FONT, min(max(size, SMALLEST), LARGEST))


def _defaults(document: Any) -> tuple[str, float]:
    """What the file uses where nothing else is said."""
    from docx.oxml.ns import qn

    look = document.styles.element.find(f"{qn('w:docDefaults')}/{qn('w:rPrDefault')}/{qn('w:rPr')}")
    fonts = None if look is None else look.find(qn("w:rFonts"))
    size = None if look is None else look.find(qn("w:sz"))
    name = "" if fonts is None else str(fonts.get(qn("w:ascii"), ""))
    if fonts is not None and not name:
        name = _theme_font(document)
    return name, SIZE if size is None else int(size.get(qn("w:val"))) / 2


def _theme_font(document: Any) -> str:
    theme = next(
        (r.target_part for r in document.part.rels.values() if r.reltype.endswith("/theme")), None
    )
    found = re.search(rb'<a:minorFont>\s*<a:latin typeface="([^"]+)"', theme.blob if theme else b"")
    return found[1].decode("utf-8") if found else ""


def letter_date(now: datetime) -> str:
    day = now.astimezone()
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def letter_ending(greeting: str) -> str:
    """The usual rule: "faithfully" only if no person and no name is in the greeting."""
    return "Yours faithfully," if greeting.lower().startswith("dear sir") else "Yours sincerely,"


def letter_paragraphs(letter: CoverLetter) -> list[str]:
    return [" ".join(clean(line.text) for line in part) for part in letter.paragraphs]


def make_letter(
    facts: LetterFacts, contact: ContactDetails, now: datetime, look: Look | None = None
) -> bytes:
    from docx import Document  # Slow to load, so not when the app starts.
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    look = look or Look()
    document: Any = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.5)
    section.top_margin = section.bottom_margin = Cm(2.0)
    normal = document.styles["Normal"]
    normal.font.name, normal.font.size = look.font, Pt(look.size)
    fonts = normal.element.get_or_add_rPr().get_or_add_rFonts()
    for name in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(name), look.font)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.1

    def line(text: str, after: float = 0, *, bold: bool = False, size: float = 0) -> None:
        if not (text := clean(text)):
            return
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(after)
        run = paragraph.add_run(text)
        run.bold = bold or None
        if size:
            run.font.size = Pt(size)

    line(contact.full_name, 2, bold=True, size=look.size + 5)
    details = contact_lines(contact)
    for number, text in enumerate(details, start=1):
        line(text, 16 if number == len(details) else 0)
    line(letter_date(now), 14)
    company = "" if facts.company == NOT_NAMED else facts.company
    if company:
        line(company, 0 if facts.location else 14)
    if facts.location:
        line(facts.location, 14)
    line(f"Application for {facts.title}", 12, bold=True)
    line(facts.letter.greeting, 8)
    for text in letter_paragraphs(facts.letter):
        line(text, 8)
    line(letter_ending(facts.letter.greeting), 26)
    line(contact.full_name)

    name = clean(contact.full_name)
    properties = document.core_properties
    properties.title = f"Cover letter {DASH} {name}"[:255]
    properties.author = properties.last_modified_by = name[:255]
    properties.comments = ""
    properties.created = properties.modified = now
    file = io.BytesIO()
    document.save(file)
    return file.getvalue()

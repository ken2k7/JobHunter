"""Word resumes of the fictional Sam Rivera in the ways that real people make them.

Each function builds the same facts with another layout. No text or picture is from a real person.
"""

from __future__ import annotations

import io
import json
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

PERSON = Path(__file__).resolve().parents[1] / "fixtures" / "sample_person"
PROFILE: dict[str, Any] = json.loads((PERSON / "profile.json").read_text(encoding="utf-8"))
CONTACT: dict[str, Any] = json.loads((PERSON / "contact.json").read_text(encoding="utf-8"))
JOBS: list[dict[str, Any]] = PROFILE["experience"]
DATES = ("March 2019 \u2013 Present", "May 2016 \u2013 Feb 2019", "2014 \u2013 2016")
SKILLS = [skill["name"] for skill in PROFILE["skills"]]
SUMMARY = ". ".join(fact["text"] for fact in PROFILE["summary_facts"]) + "."
BLUE, GREY = RGBColor(0x1F, 0x4E, 0x79), RGBColor(0x59, 0x59, 0x59)


def picture() -> io.BytesIO:
    """A plain grey square in place of a photo."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\xb8" * 60 for _ in range(60))
    size = struct.pack(">IIBBBBB", 60, 60, 8, 0, 0, 0, 0)
    parts = [chunk(b"IHDR", size), chunk(b"IDAT", zlib.compress(rows)), chunk(b"IEND", b"")]
    return io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"".join(parts))


def saved(document: Any) -> bytes:
    file = io.BytesIO()
    document.save(file)
    return file.getvalue()


def new_document(font: str, size: float) -> Any:
    document = Document()
    document.styles["Normal"].font.name = font
    document.styles["Normal"].font.size = Pt(size)
    document.styles["Normal"].paragraph_format.space_after = Pt(3)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(document.sections[0], side, Cm(1.8))
    return document


def run(paragraph: Any, text: str, **look: Any) -> Any:
    added = paragraph.add_run(text)
    for name, value in look.items():
        if name == "color":
            added.font.color.rgb = value
        else:
            setattr(added.font, name, value)
    return added


def heading(place: Any, text: str) -> None:
    paragraph = place.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(10)
    run(paragraph, text.upper(), bold=True, size=Pt(12), color=BLUE)


def contact_line() -> str:
    return " | ".join((CONTACT["phone"], CONTACT["email"], CONTACT["city_country"]))


# --- The layouts --------------------------------------------------------------------------


def two_columns() -> bytes:
    """A table without lines: a coloured column with a photo, and the jobs beside it."""
    document = new_document("Georgia", 10)
    run(document.sections[0].header.paragraphs[0], contact_line(), color=GREY, size=Pt(9))
    table = document.add_table(rows=1, cols=2)
    table.autofit = False
    side, main = table.rows[0].cells
    side.width, main.width = Cm(5.2), Cm(12.4)
    side._tc.get_or_add_tcPr().append(
        parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="DCE6F1"/>')
    )
    side.paragraphs[0].add_run().add_picture(picture(), width=Cm(3))
    heading(side, "Skills")
    for name in SKILLS:
        side.add_paragraph(name, "List Bullet")
    heading(side, "Languages")
    for language in PROFILE["languages"]:
        side.add_paragraph(f"{language['name']} ({language['level']})")
    run(main.paragraphs[0], "Sam Rivera", bold=True, size=Pt(24), color=BLUE)
    run(main.add_paragraph(), PROFILE["headline"], italic=True, color=GREY, size=Pt(11))
    heading(main, "Profile")
    main.add_paragraph(SUMMARY)
    heading(main, "Experience")
    for job, dates in zip(JOBS, DATES, strict=True):
        title = main.add_paragraph()
        title.paragraph_format.tab_stops.add_tab_stop(Cm(12), WD_TAB_ALIGNMENT.RIGHT)
        run(title, job["title"], bold=True)
        run(title, f"\t{dates}", color=GREY, size=Pt(9))
        run(main.add_paragraph(), f"{job['employer']}, {job['location']}", italic=True)
        for bullet in job["bullets"]:
            point = main.add_paragraph(style="List Bullet")
            run(point, bullet["text"], color=RGBColor(0x26, 0x26, 0x26))
        point.paragraph_format.space_after = Pt(9)  # Room before the next job.
    heading(main, "Education")
    main.add_paragraph("Diploma in Logistics, Example Technical College, 2008 \u2013 2010")
    heading(main, "Certificates")
    main.add_paragraph("Forklift Operator Licence, Example Safety Board, 2021")
    return saved(document)


def typed_points() -> bytes:
    """Points typed by hand, some with a bold start, and sections that the profile does not have."""
    document = new_document("Arial", 10.5)
    run(document.add_paragraph(), "SAM RIVERA", bold=True, size=Pt(18))
    run(document.add_paragraph(), PROFILE["headline"].upper(), bold=True, color=BLUE)
    document.add_paragraph(contact_line())
    heading(document, "Career summary")
    for fact in PROFILE["summary_facts"]:
        document.add_paragraph(f"\u2022\t{fact['text']}.")
    skills = document.add_paragraph()
    run(skills, "Key skills: ", bold=True)
    run(skills, " | ".join(SKILLS))
    heading(document, "Employment")
    for job, dates in zip(JOBS, DATES, strict=True):
        place = document.add_paragraph()
        run(place, f"{job['employer']}, {job['location']}", bold=True)
        document.add_paragraph(f"{job['title']} ({dates})")
        for number, bullet in enumerate(job["bullets"]):
            if job is JOBS[0] and number == 3:
                run(document.add_paragraph(), "Other duties:", underline=True)
            point = document.add_paragraph()
            point.paragraph_format.left_indent = Cm(1)
            point.paragraph_format.first_line_indent = Cm(-0.6)
            run(point, "\u2022\t")
            first, _, rest = bullet["text"].partition(" ")
            run(point, first, bold=True)
            run(point, f" {rest}.")
        document.add_paragraph()
    heading(document, "Education and licences")
    document.add_paragraph("Diploma in Logistics, Example Technical College, 2010")
    document.add_paragraph("Forklift Operator Licence, 2021")
    document.add_paragraph("Languages: English (fluent), Spanish (native)")
    heading(document, "Personal details")
    document.add_paragraph("Visa: transferable residence permit. Driving licence: Qatar.")
    document.add_paragraph("References are available on request.")
    return saved(document)


def line_breaks() -> bytes:
    """Each job is a single paragraph with Shift+Enter at the end of each line."""
    document = new_document("Calibri", 11)
    top = document.add_paragraph()
    run(top, "Sam Rivera", bold=True, size=Pt(20)).add_break()
    run(top, PROFILE["headline"]).add_break()
    run(top, contact_line(), size=Pt(9))
    document.add_paragraph(SUMMARY)
    for job, dates in zip(JOBS, DATES, strict=True):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(12)
        run(paragraph, f"{job['title']}, {job['employer']}, {dates}", bold=True)
        for bullet in job["bullets"]:
            paragraph.runs[-1].add_break()
            run(paragraph, f"- {bullet['text']}")
    document.add_paragraph(f"Skills: {', '.join(SKILLS)}")
    document.add_paragraph("Education: Diploma in Logistics, Example Technical College")
    document.add_paragraph("Licence: Forklift Operator Licence. English and Spanish.")
    return saved(document)


def sentences() -> bytes:
    """Each job is described in sentences, without points."""
    document = new_document("Cambria", 11)
    document.add_heading("Sam Rivera", 0)
    document.add_paragraph(contact_line())
    document.add_paragraph(SUMMARY)
    document.add_heading("Work", 1)
    for job, dates in zip(JOBS, DATES, strict=True):
        document.add_heading(f"{job['title']}, {job['employer']}", 2)
        document.add_paragraph(dates)
        document.add_paragraph(" ".join(f"{bullet['text']}." for bullet in job["bullets"]))
    document.add_heading("Skills", 1)
    document.add_paragraph(", ".join(SKILLS) + ".")
    document.add_paragraph("Diploma in Logistics, Forklift Operator Licence, English, Spanish")
    return saved(document)


def tables() -> bytes:
    """A table with lines for each job, as many engineers in the Gulf have it."""
    document = new_document("Times New Roman", 11)
    run(document.add_paragraph(), "CURRICULUM VITAE", bold=True, underline=True, size=Pt(14))
    details = document.add_table(rows=0, cols=2, style="Table Grid")
    for label, value in (
        ("Name", "Sam Rivera"),
        ("Mobile", CONTACT["phone"]),
        ("Email", CONTACT["email"]),
        ("Nationality", "Spanish"),
        ("Position", PROFILE["headline"]),
    ):
        row = details.add_row().cells
        run(row[0].paragraphs[0], label, bold=True)
        row[1].paragraphs[0].add_run(value)
    run(document.add_paragraph(), "Objective", bold=True)
    document.add_paragraph(SUMMARY)
    run(document.add_paragraph(), "Professional experience", bold=True)
    for number, (job, dates) in enumerate(zip(JOBS, DATES, strict=True), 1):
        table = document.add_table(rows=0, cols=2, style="Table Grid")
        for label, value in (
            (f"{number}. Company", job["employer"]),
            ("Position", job["title"]),
            ("Period", dates),
            ("Location", job["location"]),
        ):
            row = table.add_row().cells
            run(row[0].paragraphs[0], label, bold=True)
            row[1].paragraphs[0].add_run(value)
        duties = table.add_row()
        cell = duties.cells[0].merge(duties.cells[1])
        run(cell.paragraphs[0], "Duties and responsibilities:", bold=True)
        for bullet in job["bullets"]:
            cell.add_paragraph(f"{bullet['text']}.", "List Number")
        document.add_paragraph()
    skills = document.add_table(rows=0, cols=2, style="Table Grid")
    for name in SKILLS:
        row = skills.add_row().cells
        row[0].paragraphs[0].add_run(name)
        row[1].paragraphs[0].add_run("Expert")
    document.add_paragraph("Diploma in Logistics. Forklift Operator Licence. English, Spanish.")
    document.add_paragraph("I hereby declare that the above details are true.")
    return saved(document)


_BOX = """<w:r {ns}><mc:AlternateContent>
<mc:Choice Requires="wps"><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">
<wp:extent cx="5400000" cy="900000"/><wp:docPr id="7" name="Box"/><a:graphic>
<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr><a:xfrm><a:off x="0" y="0"/>
<a:ext cx="5400000" cy="900000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
</wps:spPr><wps:txbx><w:txbxContent>{text}</w:txbxContent></wps:txbx><wps:bodyPr/></wps:wsp>
</a:graphicData></a:graphic></wp:inline></w:drawing></mc:Choice>
<mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>{text}</w:txbxContent></v:textbox>
</v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>"""
_BOX_NAMES = " ".join(
    f'xmlns:{name}="{address}"'
    for name, address in {
        "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
        "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
        "v": "urn:schemas-microsoft-com:vml",
    }.items()
)


def boxes() -> bytes:
    """A text box with the first lines, and frames around each point, as in Word's templates."""
    document = new_document("Calibri", 11)
    document.add_paragraph("Sam Rivera")
    lines = "".join(
        f"<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>{line}</w:t></w:r></w:p>"
        for line in (PROFILE["headline"], contact_line(), SUMMARY)
    )
    document.add_paragraph()._p.append(parse_xml(_BOX.format(ns=_BOX_NAMES, text=lines)))
    for job, dates in zip(JOBS, DATES, strict=True):
        document.add_heading(f"{job['title']}, {job['employer']}", 2)
        document.add_paragraph(dates)
        for bullet in job["bullets"]:
            point = document.add_paragraph(bullet["text"], "List Bullet")._p
            frame = parse_xml(f"<w:sdt {nsdecls('w')}><w:sdtPr/><w:sdtContent/></w:sdt>")
            point.addprevious(frame)
            frame.find(qn("w:sdtContent")).append(point)
    document.add_paragraph("Diploma in Logistics. Forklift Operator Licence. English, Spanish.")
    document.add_paragraph("; ".join(SKILLS))
    return saved(document)


def simple() -> bytes:
    return (PERSON / "resume_detailed.docx").read_bytes()


LAYOUTS: dict[str, Callable[[], bytes]] = {
    layout.__name__: layout
    for layout in (simple, two_columns, typed_points, line_breaks, sentences, tables, boxes)
}

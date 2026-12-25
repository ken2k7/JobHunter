"""Reading a resume on Dad's laptop (SPEC.md Section 14.1)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from pypdf import PdfReader, PdfWriter

from jobhelper.app.errors import ApiError
from jobhelper.app.services.resume_text import extract_text, plain_file_name

SAMPLES = Path("fixtures/sample_person")
FILLER = "Planned daily routes for delivery vehicles and trained new warehouse staff every month."


def word(document: object) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)  # type: ignore[attr-defined]
    return buffer.getvalue()


def pdf(lines: list[str], pages: int = 1) -> bytes:
    """A small PDF with real text, written by hand."""
    text = " T* ".join(f"({line}) Tj" for line in lines)
    stream = f"BT /F1 12 Tf 14 TL 50 700 Td {text} ET".encode()
    kids = " ".join(f"{4 + n} 0 R" for n in range(pages))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *[
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + pages} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        ]
        * pages,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    out = io.BytesIO(b"%PDF-1.4\n")
    out.seek(0, io.SEEK_END)
    places = []
    for number, content in enumerate(objects, start=1):
        places.append(out.tell())
        out.write(b"%d 0 obj\n%s\nendobj\n" % (number, content))
    start = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % place for place in places))
    out.write(b"trailer << /Size %d /Root 1 0 R >>\n" % (len(objects) + 1))
    out.write(b"startxref\n%d\n%%%%EOF" % start)
    return out.getvalue()


def refused(name: str, data: bytes) -> str:
    with pytest.raises(ApiError) as caught:
        extract_text(name, data)
    return caught.value.detail.code


def test_reads_the_sample_resume_in_order() -> None:
    text = extract_text("Resume.DOCX", (SAMPLES / "resume_detailed.docx").read_bytes())
    lines = text.splitlines()
    assert lines[0] == "Sam Rivera"
    assert "- Reduced late dispatches by 22% in one year" in lines
    assert text.index("Example Freight Co") < text.index("Sample Cargo LLC")


def test_reads_headers_tables_and_text_boxes_once() -> None:
    document = Document()
    document.sections[0].header.paragraphs[0].text = "Sam Rivera in the header"
    document.sections[0].footer.paragraphs[0].text = "Footer line"
    document.add_paragraph("Before the table")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Merged cell"
    box = (
        "<w:r {ns} xmlns:mc='http://schemas.openxmlformats.org/markup-compatibility/2006'>"
        "<mc:AlternateContent><mc:Choice Requires='wps'><w:txbxContent><w:p><w:r><w:t>Box text"
        "</w:t></w:r></w:p></w:txbxContent></mc:Choice><mc:Fallback><w:txbxContent><w:p><w:r>"
        "<w:t>Box text</w:t></w:r></w:p></w:txbxContent></mc:Fallback></mc:AlternateContent></w:r>"
    ).format(ns=nsdecls("w"))
    paragraph = document.add_paragraph(FILLER)
    paragraph._p.append(parse_xml(box))
    deleted = f"<w:del {nsdecls('w')}><w:r><w:delText>Old secret</w:delText></w:r></w:del>"
    paragraph._p.append(parse_xml(deleted))
    document.add_paragraph("One item", style="List Bullet")
    lines = extract_text("a.docx", word(document)).splitlines()
    assert lines == [
        "Sam Rivera in the header",
        "Before the table",
        "Merged cell",
        FILLER,
        "Box text",
        "- One item",
        "Footer line",
    ]


def test_reads_a_text_pdf_whatever_its_name_is() -> None:
    text = extract_text("resume", pdf(["Sam Rivera", FILLER]))
    assert text.splitlines()[0] == "Sam Rivera"
    assert "trained new warehouse staff" in text


def test_a_scan_asks_for_a_word_file() -> None:
    assert refused("scan.pdf", pdf(["1"])) == "no_text"
    assert refused("empty.docx", word(Document())) == "no_text"


def test_a_locked_pdf_is_explained_and_an_open_one_is_read() -> None:
    for password, expected in (("secret", "file_locked"), ("", None)):
        writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf([FILLER, FILLER]))))
        writer.encrypt(user_password=password, owner_password="owner", algorithm="RC4-128")
        buffer = io.BytesIO()
        writer.write(buffer)
        if expected:
            assert refused("a.pdf", buffer.getvalue()) == expected
        else:
            assert "delivery vehicles" in extract_text("a.pdf", buffer.getvalue())


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("resume.doc", b"\xd0\xcf\x11\xe0" + b"x" * 200, "wrong_file_type"),
        ("photo.png", b"\x89PNG" + b"x" * 200, "wrong_file_type"),
        ("table.xlsx", b"PK\x03\x04" + b"x" * 200, "wrong_file_type"),
        ("broken.docx", b"PK\x03\x04" + b"x" * 200, "file_damaged"),
        ("broken.pdf", b"%PDF-1.7 nothing here", "file_damaged"),
        ("big.docx", b"PK" + b"x" * 10_000_000, "file_too_large"),
        ("long.pdf", pdf([FILLER], pages=31), "text_too_long"),
    ],
)
def test_other_files_get_a_clear_answer(name: str, data: bytes, code: str) -> None:
    assert refused(name, data) == code


def test_a_file_that_unpacks_to_something_huge_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * 100_000_001)
    assert len(buffer.getvalue()) < 1_000_000
    assert refused("a.docx", buffer.getvalue()) == "file_too_large"


@pytest.mark.parametrize(
    "name",
    ["resume.docx", "C:\\Users\\Sam\\resume.docx", "/home/sam/resume.docx", "..\\resume.docx"],
)
def test_only_the_file_name_is_kept(name: str) -> None:
    assert plain_file_name(name) == "resume.docx"

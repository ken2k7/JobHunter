"""Reads the text of Dad's resume on this laptop only (SPEC.md Section 14.1)."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from jobhelper.app.documents.paragraphs import is_list_item, paragraphs_in, text_of
from jobhelper.app.errors import ApiError
from jobhelper.shared.logging import log_event

MAX_FILE_BYTES = 10_000_000
MAX_UNPACKED_BYTES = 100_000_000
MAX_PAGES = 30
MAX_TEXT = 100_000
FEWEST_LETTERS = 80  # A page number or a scanner's name is not a resume.


def plain_file_name(name: str) -> str:
    """Only the last part, however a browser or Windows writes it."""
    return PurePosixPath(PureWindowsPath(name).name).name


def extract_text(name: str, data: bytes) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise ApiError("file_too_large", "This file is too big. Please use one under 10 MB.")
    if data[:1024].lstrip().startswith(b"%PDF-"):
        text = _pdf_text(data)
    elif data.startswith(b"PK") and name.lower().endswith((".docx", ".docm", ".dotx")):
        text = _word_text(data)
    else:
        raise ApiError(
            "wrong_file_type",
            "Please choose a Word file (.docx) or a PDF. "
            "To change an old Word file, open it and use Save As.",
        )
    text = _tidy(text)
    if sum(char.isalpha() for char in text) < FEWEST_LETTERS:
        raise ApiError(
            "no_text",
            "This file has no text that can be read. It may be a scan or a picture. "
            "Please choose the Word file, or a PDF saved from Word.",
        )
    if len(text) > MAX_TEXT:
        raise ApiError("text_too_long", "This file is too long for a resume. Please check it.")
    return text


def _tidy(text: str) -> str:
    text = "".join(c for c in text if c in "\n\t" or c.isprintable() or c.isspace())
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _cannot_read(error: Exception) -> ApiError:
    log_event("resume_not_readable", error=error)
    return ApiError(
        "file_damaged", "This file can't be opened. Please open it, save it again and retry."
    )


# --- PDF ----------------------------------------------------------------------------------


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ApiError("file_locked", "This PDF has a password. Please save it without one.")
        count = len(reader.pages)
        text = "\n\n".join(page.extract_text() for page in reader.pages[:MAX_PAGES])
    except ApiError:
        raise
    except Exception as error:  # pypdf raises many kinds for a damaged file.
        raise _cannot_read(error) from error
    if count > MAX_PAGES:
        raise ApiError("text_too_long", "This file is too long for a resume. Please check it.")
    return text


# --- Word ---------------------------------------------------------------------------------


def _word_text(data: bytes) -> str:
    from docx import Document

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise ApiError("file_too_large", "This file is too big to read.")
        document = Document(io.BytesIO(data))
        headers: dict[str, str] = {}
        footers: dict[str, str] = {}
        for section in document.sections:
            for part in (section.first_page_header, section.header, section.even_page_header):
                if not part.is_linked_to_previous:
                    headers[str(part.part.partname)] = _paragraphs(part._element)
            for end in (section.first_page_footer, section.footer, section.even_page_footer):
                if not end.is_linked_to_previous:
                    footers[str(end.part.partname)] = _paragraphs(end._element)
        # Names and phone numbers are often in the header, and the form looks at the top.
        return "\n".join([*headers.values(), _paragraphs(document.element.body), *footers.values()])
    except ApiError:
        raise
    except Exception as error:
        raise _cannot_read(error) from error


def _paragraphs(root: Any) -> str:
    """Every paragraph in reading order, including tables and text boxes."""
    return "\n".join(
        f"- {text}" if is_list_item(paragraph) and text.strip() else text
        for paragraph in paragraphs_in(root)
        for text in [text_of(paragraph)]
    )

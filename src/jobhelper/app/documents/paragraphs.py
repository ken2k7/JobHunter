"""Reading and changing single paragraphs of a Word file that somebody else has made."""

from __future__ import annotations

import re
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
SPACE = "{http://www.w3.org/XML/1998/namespace}space"
BREAKS = {f"{W}tab": "\t", f"{W}br": "\n", f"{W}cr": "\n", f"{W}noBreakHyphen": "-"}
# Settings also name tabs. Tracked changes keep the text that was deleted or moved away.
_DELETED = (f"{W}del", f"{W}moveFrom")
_NO_TEXT = (f"{W}p", f"{W}pPr", f"{W}rPr", *_DELETED)
_PICTURES = (f"{W}drawing", f"{W}pict", f"{W}object", f"{MC}AlternateContent")
_HOLDERS = {f"{W}{name}" for name in ("hyperlink", "ins", "sdt", "smartTag", "customXml")}
# A bullet that was typed by hand. A letter "o" is one only before a tab.
_TYPED_MARK = re.compile(
    r"\s*(?:[\u2022\u25cf\u25aa\u25a0\u25e6\u2023\u25cb\u00b7\u2713\u2714\u27a2\u27a4\uf0a7\uf0b7"
    r"\uf0d8\uf0fc]\s*|[-*\u2013\u2014>]\s+|o\t\s*)"
)


# --- Reading ------------------------------------------------------------------------------


def paragraphs_in(root: Any) -> Iterator[Any]:
    """In reading order, with tables and text boxes.

    Word stores each text box twice, the second time for very old versions. That copy is left out.
    """
    for paragraph in root.iter(f"{W}p"):
        if not any(True for _ in paragraph.iterancestors(f"{MC}Fallback")):
            yield paragraph


def pieces(element: Any) -> Iterator[str]:
    """Text of one paragraph. Paragraphs inside a text box are handled on their own."""
    for child in element:
        if child.tag == f"{W}t":
            yield child.text or ""
        elif child.tag in BREAKS:
            yield BREAKS[child.tag]
        elif child.tag not in _NO_TEXT:
            yield from pieces(child)


def text_of(paragraph: Any) -> str:
    return "".join(pieces(paragraph))


def is_list_item(paragraph: Any) -> bool:
    properties = paragraph.find(f"{W}pPr")
    if properties is None:
        return False
    style = properties.find(f"{W}pStyle")
    named = style is not None and str(style.get(f"{W}val", "")).startswith("List")
    return named or properties.find(f"{W}numPr") is not None


def typed_mark(text: str) -> int:
    """How many letters at the start are only a bullet that was typed by hand."""
    match = _TYPED_MARK.match(text)
    return match.end() if match else len(text) - len(text.lstrip())


# --- Changing the text --------------------------------------------------------------------


def _runs(paragraph: Any) -> list[Any]:
    """The pieces with one look each, without the ones that belong to a text box inside."""
    return [
        run
        for run in paragraph.iter(f"{W}r")
        if next(run.iterancestors(f"{W}p"), None) is paragraph
    ]


def _has_picture(element: Any) -> bool:
    return any(True for _ in element.iter(*_PICTURES))


def _cut(run: Any, start: int) -> tuple[int, int]:
    """Keeps the first ``start`` letters. Says how many there were and how many are gone."""
    seen = gone = 0
    for child in list(run):
        if child.tag == f"{W}t":
            text = child.text or ""
            kept = text[: max(start - seen, 0)]
            seen += len(text)
            gone += len(text) - len(kept)
            if kept:
                child.text = kept
                child.set(SPACE, "preserve")
            else:
                run.remove(child)
        elif child.tag in BREAKS:
            seen += 1
            if seen > start:
                run.remove(child)
                gone += 1
    return seen, gone


def _outermost(run: Any, paragraph: Any) -> Any:
    """The child of the paragraph that holds this run."""
    while run.getparent() is not paragraph:
        run = run.getparent()
    return run


def _tidy(paragraph: Any) -> None:
    for run in _runs(paragraph):
        if all(child.tag == f"{W}rPr" for child in run):
            run.getparent().remove(run)
    for deleted in list(paragraph.iter(f"{W}del", f"{W}moveFrom")):
        deleted.getparent().remove(deleted)
    for holder in reversed([e for e in paragraph.iter() if e.tag in _HOLDERS]):
        if not any(True for _ in holder.iter(f"{W}r")):
            holder.getparent().remove(holder)


def new_run(paragraph: Any, look: Any | None, text: str) -> Any:
    run = paragraph.makeelement(f"{W}r")
    if look is not None:
        run.append(deepcopy(look))
    words = run.makeelement(f"{W}t")
    words.text = text
    words.set(SPACE, "preserve")
    run.append(words)
    return run


def replace_text(paragraph: Any, start: int, text: str) -> None:
    """Keeps the first ``start`` letters. The new text looks like most of the old text did."""
    position = 0
    place: tuple[Any, bool] | None = None  # A child of the paragraph, and whether to go before it.
    looks: list[tuple[bool, int, Any]] = []
    for run in _runs(paragraph):
        length, gone = _cut(run, start - position)
        position += length
        if not gone:
            continue
        outer = _outermost(run, paragraph)
        if place is None:
            place = (outer, length == gone)
        # Letters of a link are blue, so they count only when there is nothing else.
        looks.append((outer is run, gone, run.find(f"{W}rPr")))
    if not text:
        _tidy(paragraph)
        return
    look = max(looks, key=lambda item: item[:2])[2] if looks else None
    run = new_run(paragraph, look, text)
    if place is None:
        paragraph.append(run)
    elif place[1]:
        place[0].addprevious(run)
    else:
        place[0].addnext(run)
    _tidy(paragraph)


# --- Moving what is inside a paragraph ----------------------------------------------------


def take_content(paragraph: Any) -> list[Any]:
    """Copies of everything except the paragraph's own settings and its pictures."""
    return [
        deepcopy(child) for child in paragraph if child.tag != f"{W}pPr" and not _has_picture(child)
    ]


def put_content(paragraph: Any, content: list[Any]) -> None:
    for child in list(paragraph):
        if child.tag != f"{W}pPr" and not _has_picture(child):
            paragraph.remove(child)
    paragraph.extend(content)


def copy_after(paragraph: Any) -> Any:
    """One more paragraph with the same settings, right after this one."""
    copy = deepcopy(paragraph)
    for child in list(copy):
        if _has_picture(child):
            copy.remove(child)
    for name in ("paraId", "textId"):
        copy.attrib.pop(f"{W14}{name}", None)
    paragraph.addnext(copy)
    return copy


def _is_needed(paragraph: Any) -> bool:
    """A table cell and a text box must end with a paragraph, and one can end a section."""
    parent = paragraph.getparent()
    if paragraph.find(f"{W}pPr/{W}sectPr") is not None:
        return True
    if parent.tag not in (f"{W}tc", f"{W}txbxContent"):
        return False
    others = [child for child in parent if child is not paragraph]
    return not others or others[-1].tag not in (f"{W}p", f"{W}sdt")


def remove(paragraph: Any, pictures_to: Any | None = None) -> None:
    """Takes a paragraph out. A picture that is fixed to it moves to another paragraph."""
    if pictures_to is not None:
        for child in list(paragraph):
            if _has_picture(child):
                pictures_to.append(child)
    parent = paragraph.getparent()
    if _is_needed(paragraph) or _has_picture(paragraph):
        put_content(paragraph, [])
        for bullet in list(paragraph.iterfind(f"{W}pPr/{W}numPr")):
            bullet.getparent().remove(bullet)
        return
    parent.remove(paragraph)
    # A frame around a single paragraph may not stay empty.
    while parent.tag == f"{W}sdtContent" and not len(parent):
        frame = parent.getparent()
        parent = frame.getparent()
        parent.remove(frame)


def remove_empty_rows(root: Any, before: set[Any]) -> None:
    """Rows of a table that have lost all their text. ``before`` had none from the start."""
    for row in list(root.iter(f"{W}tr")):
        if row not in before and is_empty_row(row):
            row.getparent().remove(row)


def is_empty_row(row: Any) -> bool:
    return not _has_picture(row) and not any(text_of(p).strip() for p in row.iter(f"{W}p"))


# --- Lines inside one paragraph -----------------------------------------------------------


def _is_line_break(element: Any) -> bool:
    kind = element.get(f"{W}type")
    return element.tag == f"{W}cr" or (element.tag == f"{W}br" and kind in (None, "textWrapping"))


def split_lines(paragraph: Any) -> list[Any]:
    """Makes a paragraph of each line, for a file where all lines are in one paragraph.

    They look the same as before: the space between paragraphs goes only around all of them.
    """
    settings = paragraph.find(f"{W}pPr")
    if settings is not None and (
        settings.find(f"{W}sectPr") is not None or settings.find(f"{W}numPr") is not None
    ):
        return [paragraph]
    groups: list[list[Any]] = [[]]
    for child in paragraph:
        if child.tag == f"{W}pPr":
            continue
        breaks = [item for item in child.iter() if _is_line_break(item)]
        if not breaks:
            groups[-1].append(child)
            continue
        if child.tag != f"{W}r" or _has_picture(child):
            return [paragraph]
        look = child.find(f"{W}rPr")
        for item in list(child):
            if item is look:
                continue
            if _is_line_break(item):
                groups.append([])
                continue
            last = groups[-1]
            if not last or last[-1].get("part-of") != str(id(child)):
                part = paragraph.makeelement(f"{W}r")
                part.set("part-of", str(id(child)))
                if look is not None:
                    part.append(deepcopy(look))
                last.append(part)
            last[-1].append(deepcopy(item))
    if len(groups) == 1:
        return [paragraph]
    for group in groups:
        for part in group:
            part.attrib.pop("part-of", None)
    lines = [paragraph]
    for child in list(paragraph):
        if child.tag != f"{W}pPr":
            paragraph.remove(child)
    for _ in groups[1:]:
        lines.append(copy_after(lines[-1]))
    for number, (line, group) in enumerate(zip(lines, groups, strict=True)):
        line.extend(group)
        spacing = line.get_or_add_pPr().get_or_add_spacing()
        for side, is_edge in (("before", number == 0), ("after", number == len(lines) - 1)):
            if not is_edge:
                spacing.set(f"{W}{side}", "0")
                spacing.attrib.pop(f"{W}{side}Autospacing", None)
                spacing.attrib.pop(f"{W}{side}Lines", None)
    return lines


def drop_history(root: Any) -> None:
    """Accepts tracked changes and removes comments and hidden words.

    An employer must not see them.
    """
    for name in ("commentRangeStart", "commentRangeEnd", "commentReference"):
        for element in list(root.iter(f"{W}{name}")):
            element.getparent().remove(element)
    for element in list(root.iter(*_DELETED)):
        element.getparent().remove(element)
    for element in list(root.iter()):
        if isinstance(element.tag, str) and element.tag.startswith(W):
            if element.tag.endswith("PrChange"):
                element.getparent().remove(element)
            elif element.tag in (f"{W}ins", f"{W}moveTo"):
                for child in list(element):
                    element.addprevious(child)
                element.getparent().remove(element)
    for hidden in list(root.iter(f"{W}vanish")):
        look = hidden.getparent()
        run = look.getparent()
        if hidden.get(f"{W}val") not in ("0", "false", "off") and run.tag == f"{W}r":
            run.getparent().remove(run)

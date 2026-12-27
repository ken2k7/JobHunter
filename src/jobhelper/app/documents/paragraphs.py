"""Reading and changing single paragraphs of a Word file that somebody else has made."""

from __future__ import annotations

import re
from collections.abc import Iterator
from copy import deepcopy
from difflib import SequenceMatcher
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
_TOKENS = re.compile(r"\s+|\w+|[^\w\s]")
SHORT = 3  # Letters between two changes that are too few to stand alone.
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


def list_look(paragraph: Any) -> tuple[str, ...]:
    """The style, the level and the indent. Points of one list have the same."""
    properties = paragraph.find(f"{W}pPr")
    if properties is None:
        return ("", "", "")
    found = []
    for path, name in (("pStyle", "val"), ("numPr/{W}ilvl", "val"), ("ind", "left")):
        element = properties.find(f"{W}{path}".replace("{W}", W))
        found.append("" if element is None else str(element.get(f"{W}{name}", "")))
    return tuple(found)


def is_empty(paragraph: Any) -> bool:
    return not text_of(paragraph).strip() and not _has_picture(paragraph)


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


def _outermost(run: Any, paragraph: Any) -> Any:
    """The child of the paragraph that holds this run."""
    while run.getparent() is not paragraph:
        run = run.getparent()
    return run


def _tidy(paragraph: Any) -> None:
    for run in _runs(paragraph):
        for child in run.findall(f"{W}t"):
            if not child.text:
                run.remove(child)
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


def replace_range(paragraph: Any, start: int, end: int, text: str) -> None:
    """New text for these letters. It looks like most of the old letters did."""
    touched: list[tuple[Any, Any, int, int]] = []  # run, piece, first and last letter in it
    beside: tuple[Any, int] | None = None  # Where new words go when no old ones are replaced.
    position = 0
    for run in _runs(paragraph):
        for child in run:
            if child.tag != f"{W}t" and child.tag not in BREAKS:
                continue
            size = len(child.text or "") if child.tag == f"{W}t" else 1
            first, last = max(start - position, 0), min(end - position, size)
            if last > first:
                touched.append((run, child, first, last))
            elif child.tag == f"{W}t" and (
                position < start <= position + size or (position == end and beside is None)
            ):
                beside = child, start - position
            position += size
    letters: dict[Any, int] = {}
    for run, child, first, last in touched:
        if child.tag == f"{W}t":
            letters[run] = letters.get(run, 0) + last - first
    # Letters of a link are blue, so they count only when there is nothing else.
    best = max(
        letters, key=lambda run: (_outermost(run, paragraph) is run, letters[run]), default=None
    )
    is_placed = not text
    for run, child, first, last in touched:
        if child.tag != f"{W}t":
            run.remove(child)
            continue
        old = child.text or ""
        new = "" if is_placed or run is not best else text
        is_placed = is_placed or run is best
        child.text = old[:first] + new + old[last:]
        child.set(SPACE, "preserve")
    if not is_placed and beside is not None:
        child, at = beside
        old = child.text or ""
        child.text = old[:at] + text + old[at:]
        child.set(SPACE, "preserve")
    elif not is_placed:
        runs = _runs(paragraph)
        paragraph.append(new_run(paragraph, runs[-1].find(f"{W}rPr") if runs else None, text))
    _tidy(paragraph)


def replace_text(paragraph: Any, start: int, text: str) -> None:
    """Keeps the first ``start`` letters."""
    replace_range(paragraph, start, max(len(text_of(paragraph)), start), text)


def change_words(paragraph: Any, start: int, text: str) -> None:
    """Changes only the words that are different, so bold or coloured words stay as they are."""
    old = _TOKENS.findall(text_of(paragraph)[start:])
    new = _TOKENS.findall(text)
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    changes: list[list[int]] = []
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            continue
        # Single words between two changes belong to them. Otherwise the looks get mixed up.
        if changes and len("".join(old[changes[-1][1] : a]).strip()) <= SHORT:
            changes[-1][1], changes[-1][3] = b, d
        else:
            changes.append([a, b, c, d])
    places = [start]
    for token in old:
        places.append(places[-1] + len(token))
    for a, b, c, d in reversed(changes):
        replace_range(paragraph, places[a], places[b], "".join(new[c:d]))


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


def copy_after(paragraph: Any, pattern: Any | None = None) -> Any:
    """One more paragraph right after this one, with the settings of this one or of a pattern."""
    copy = deepcopy(paragraph if pattern is None else pattern)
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

"""Finds the orders that the AI adds to an answer when a file has to change (SPEC.md Section 18.4).

They stand at the end of the answer, between two marks. Dad does not see them. They are only words:
what really changes is decided by the same checks as for a new resume.
"""

from __future__ import annotations

from jobhelper.app.services.versions import DocumentKind

MARKS: dict[DocumentKind, str] = {"resume": "change_resume", "cover_letter": "change_letter"}
LONGEST_WISH = 6_000


class WishFinder:
    """Takes the orders out of an answer while it arrives in pieces."""

    def __init__(self) -> None:
        self._waiting = ""
        self._inside: DocumentKind | None = None
        self._found: dict[DocumentKind, list[str]] = {}

    @property
    def wishes(self) -> dict[DocumentKind, str]:
        return {
            kind: text[:LONGEST_WISH]
            for kind, parts in self._found.items()
            if (text := "\n".join(filter(None, map(str.strip, parts))))
        }

    def add(self, piece: str) -> str:
        """The words that Dad may see now. A mark that has only begun is held back."""
        text, self._waiting = self._waiting + piece, ""
        shown = []
        while text:
            if self._inside is not None:
                before, mark, rest = text.partition(f"</{MARKS[self._inside]}>")
                if not mark:
                    self._waiting = text
                    break
                self._found.setdefault(self._inside, []).append(before)
                self._inside, text = None, rest
                continue
            starts = {text.find(f"<{mark}>"): kind for kind, mark in MARKS.items()}
            place = min((at for at in starts if at >= 0), default=-1)
            if place >= 0:
                self._inside = starts[place]
                shown.append(text[:place])
                text = text[place + len(MARKS[self._inside]) + 2 :]
                continue
            at = text.rfind("<")
            if at >= 0 and any(f"<{mark}>".startswith(text[at:]) for mark in MARKS.values()):
                text, self._waiting = text[:at], text[at:]
            shown.append(text)
            break
        return "".join(shown)

    def end(self) -> str:
        """An answer can end before the last mark. The order in it counts too."""
        rest, self._waiting = self._waiting, ""
        if self._inside is None:
            return rest
        self._found.setdefault(self._inside, []).append(rest.partition("</")[0])
        self._inside = None
        return ""

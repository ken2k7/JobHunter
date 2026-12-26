"""Puts the page together: one text without files, addresses or a web server around it."""

from __future__ import annotations

import secrets
from importlib import resources

_POLICY = (
    "default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
    "base-uri 'none'; form-action 'none'"
)


def _read(name: str) -> str:
    text = resources.files(__package__).joinpath(name).read_text(encoding="utf-8")
    return text.replace("\r\n", "\n")


def build_page() -> str:
    """Only the script and the style of this start may run. ``eval`` never works in this page."""
    nonce = secrets.token_urlsafe(24)
    page = _read("index.html")
    parts = {
        "{{policy}}": _POLICY.format(nonce=nonce),
        "{{nonce}}": nonce,
        "{{style}}": _read("page.css"),
        "{{script}}": _read("page.js"),
    }
    for place, content in parts.items():
        page = page.replace(place, content)
    return page

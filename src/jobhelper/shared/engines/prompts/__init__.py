"""Loads prompt files. Data goes inside named tags that it cannot close (SPEC.md Section 13)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from pydantic import BaseModel

_HEADER = re.compile(r"\A---\nname: ([a-z_]+)\nversion: (\d+)\n---\n", re.MULTILINE)
_SLOT = re.compile(r"\{([a-z_]+)\}")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    template: str

    @property
    def slots(self) -> frozenset[str]:
        return frozenset(_SLOT.findall(self.template))


def _read(file_name: str) -> str:
    text = resources.files(__name__).joinpath(file_name).read_text(encoding="utf-8")
    return text.replace("\r\n", "\n")


@cache
def load_prompt(name: str) -> Prompt:
    text = _read(f"{name}.md")
    header = _HEADER.match(text)
    if header is None or header[1] != name:
        raise ValueError(f"{name}.md needs a header with its name and version")
    body = text[header.end() :].strip()
    return Prompt(name, int(header[2]), f"{_read('_safety.md').strip()}\n\n{body}\n")


def as_data(value: Any) -> str:
    """Encode data so that text inside it can never open or close a tag."""
    if isinstance(value, str):
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    elif isinstance(value, (list, tuple)):
        value = [v.model_dump(mode="json") if isinstance(v, BaseModel) else v for v in value]
    text = json.dumps(value, ensure_ascii=False, indent=1)
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def render(name: str, **data: Any) -> str:
    prompt = load_prompt(name)
    if prompt.slots != data.keys():
        raise ValueError(f"{name} needs exactly: {', '.join(sorted(prompt.slots))}")
    encoded = {key: as_data(value) for key, value in data.items()}
    # One pass, so braces inside the data are never treated as slots.
    return _SLOT.sub(lambda match: encoded[match[1]], prompt.template)

"""Writes the API description that the interface's TypeScript types come from.

Run ``npm --prefix ui run api`` after changing a route.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jobhelper.app.events import AppEvent
from jobhelper.app.server import create_app
from jobhelper.shared.paths import resource_folder


def target() -> Path:
    return resource_folder("ui") / "src" / "api" / "openapi.json"


def describe_api() -> str:
    document: dict[str, Any] = create_app().openapi()
    # Live events are a stream, so FastAPI does not describe them as an ordinary answer.
    schema = AppEvent.model_json_schema(mode="serialization")
    document["components"]["schemas"]["AppEvent"] = schema
    document["info"]["version"] = "1"  # A new app version alone changes nothing here.
    return json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main() -> int:
    path = target()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(describe_api(), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Builds fixtures/sample_jobs/result.json, the jobs that "Look around" shows.

Run: uv run python -m scripts.build_sample_jobs

It is the result of one search with sample answers, on the day that the app moves to today.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from tests.integration.test_batch import Batch

TARGET = Path(__file__).resolve().parent.parent / "fixtures" / "sample_jobs" / "result.json"


async def build() -> None:
    with tempfile.TemporaryDirectory() as folder:
        batch = Batch(Path(folder))
        request_id = batch.send()
        await batch.worker().run_next()
        package, _, _ = batch.open(request_id)
    files = {
        name: json.loads(data) if name.endswith(".json") else data.decode()
        for name, data in package.files.items()
    }
    text = json.dumps(files, indent=1, ensure_ascii=False) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    asyncio.run(build())

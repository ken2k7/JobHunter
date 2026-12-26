"""Remembers what Gemini cost on this computer. So the monthly limit also holds after a restart."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import Field, ValidationError

from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import Contract, UtcTime, utc_now
from jobhelper.shared.paths import write_atomic
from jobhelper.shared.spending import Totals, Use

KEEP = timedelta(days=400)


class _Saved(Contract):
    at: UtcTime
    task: str
    model: str
    input_tokens: int
    output_tokens: int
    searches: int
    micro_usd: int


class _File(Contract):
    next: int = 1
    uses: dict[int, _Saved] = Field(default_factory=dict)


class UsageFile:
    """A ``UsageStore`` in one small file. Only one worker runs, so one lock is enough."""

    def __init__(self, path: Path, clock: Callable[[], datetime] = utc_now) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()

    def _read(self) -> _File:
        try:
            return _File.model_validate_json(self._path.read_bytes())
        except FileNotFoundError:
            return _File()
        except (OSError, ValidationError) as error:
            # Starting again from zero could cost more than the limit.
            log_event("usage_not_read", error=error)
            text = f"This month's Gemini use cannot be read. Check {self._path.name}."
            raise EngineError("unknown", text) from None

    def _write(self, file: _File) -> None:
        oldest = self._clock() - KEEP
        file.uses = {number: use for number, use in file.uses.items() if use.at >= oldest}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(file.model_dump(mode="json"), indent=1)
        try:
            write_atomic(self._path, text.encode("utf-8"))
        except OSError as error:
            log_event("usage_not_saved", error=error)
            raise EngineError("unknown", "The Gemini use could not be saved.") from None

    @staticmethod
    def _totals(file: _File, since: datetime) -> Totals:
        uses = [use for use in file.uses.values() if use.at >= since]
        return Totals(
            calls=len(uses),
            input_tokens=sum(use.input_tokens for use in uses),
            output_tokens=sum(use.output_tokens for use in uses),
            searches=sum(use.searches for use in uses),
            micro_usd=sum(use.micro_usd for use in uses),
        )

    def reserve(self, use: Use, since: datetime, most: int) -> int | None:
        with self._lock:
            file = self._read()
            if self._totals(file, since).micro_usd + use.micro_usd > most:
                return None
            number = file.next
            file.next += 1
            file.uses[number] = _Saved(at=self._clock(), **asdict(use))
            self._write(file)
            return number

    def correct(self, number: int, use: Use) -> None:
        with self._lock:
            file = self._read()
            file.uses[number] = _Saved(at=file.uses[number].at, **asdict(use))
            self._write(file)

    def remove(self, number: int) -> None:
        with self._lock:
            file = self._read()
            if file.uses.pop(number, None):
                self._write(file)

    def totals(self, since: datetime) -> Totals:
        with self._lock:
            return self._totals(self._read(), since)

"""Keeps Gemini within a monthly limit (SPEC.md Section 12.5).

Before a call the highest possible cost is saved. The call only starts if the month stays within
the limit with it. After the call the real use replaces it. If the real use is unknown, the
higher amount stays.

A price of $1 for a million tokens is one millionth of a dollar for each token. So tokens times
price is already the cost in millionths of a dollar.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Protocol

from jobhelper.shared.config import GeminiConfig, ModelPrice
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now

MICRO = 1_000_000


@dataclass(frozen=True)
class Use:
    task: str
    model: str
    input_tokens: int
    output_tokens: int
    searches: int
    micro_usd: int


@dataclass(frozen=True)
class Totals:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    searches: int = 0
    micro_usd: int = 0


@dataclass(frozen=True)
class Limits:
    stop_qar: float
    is_free: bool  # Google's free tier. Tokens are counted, but cost nothing.


class UsageStore(Protocol):
    def reserve(self, use: Use, since: datetime, most: int) -> int | None:
        """Saves the use and returns its number, if the total since then stays within ``most``.

        Looking and saving are one step, so two calls at the same time can't both fit."""

    def correct(self, number: int, use: Use) -> None: ...

    def remove(self, number: int) -> None: ...

    def totals(self, since: datetime) -> Totals: ...


def cost(price: ModelPrice, input_tokens: int, output_tokens: int, searches: int) -> int:
    """Millionths of a dollar, never rounded down."""
    exact = (
        Decimal(str(price.input)) * input_tokens
        + Decimal(str(price.output)) * output_tokens
        + Decimal(str(price.search)) * searches * MICRO
    )
    return math.ceil(exact)


def month_start(now: datetime) -> datetime:
    """The first day of the month where this laptop is, as a UTC time."""
    first = now.astimezone().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return first.astimezone(UTC)


def next_month(now: datetime) -> date:
    today = now.astimezone().date()
    return date(today.year + today.month // 12, today.month % 12 + 1, 1)


class SpendGuard:
    """The ``SpendingMeter`` that the Gemini engine asks before and after every request."""

    def __init__(
        self,
        store: UsageStore,
        config: GeminiConfig,
        limits: Callable[[], Limits],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._config = config
        self._limits = limits
        self._clock = clock
        self._open: dict[int, tuple[str, str]] = {}

    def _price(self, model: str) -> ModelPrice:
        prices: Mapping[str, ModelPrice] = self._config.prices
        price = prices.get(model.removeprefix("models/"))
        if price is None:
            # Without a price nobody can promise that the limit holds.
            raise EngineError("unknown", "The price of this model is missing in config.toml.")
        return price

    def _use(self, task: str, model: str, given: int, made: int, searches: int) -> Use:
        amount = 0 if self._limits().is_free else cost(self._price(model), given, made, searches)
        return Use(task, model, max(given, 0), max(made, 0), max(searches, 0), max(amount, 0))

    def micro_usd(self, qar: float) -> int:
        return int(Decimal(str(qar)) / Decimal(str(self._config.qar_per_usd)) * MICRO)

    def qar(self, micro_usd: int) -> float:
        return round(micro_usd / MICRO * self._config.qar_per_usd, 2)

    def begin(
        self, task: str, model: str, input_tokens: int, max_output_tokens: int, searches: int
    ) -> int:
        use = self._use(task, model, input_tokens, max_output_tokens, searches)
        most = self.micro_usd(self._limits().stop_qar)
        number = self._store.reserve(use, month_start(self._clock()), most)
        if number is None:
            log_event("spending_stopped", task=task, model=model)
            raise EngineError("usage_exhausted", "The monthly Gemini limit is reached.")
        self._open[number] = (task, model)
        return number

    def finish(self, call: int, input_tokens: int, output_tokens: int, searches: int) -> None:
        task, model = self._open.pop(call)
        self._store.correct(call, self._use(task, model, input_tokens, output_tokens, searches))

    def cancel(self, call: int) -> None:
        self._open.pop(call, None)
        self._store.remove(call)

    def totals(self) -> Totals:
        return self._store.totals(month_start(self._clock()))

    def has_room_for(self, model: str, input_tokens: int, output_tokens: int) -> bool:
        use = self._use("", model, input_tokens, output_tokens, 0)
        return self.totals().micro_usd + use.micro_usd <= self.micro_usd(self._limits().stop_qar)

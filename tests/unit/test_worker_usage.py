"""The file with the worker's Gemini use."""

from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jobhelper.shared.config import GeminiConfig, load_worker_config
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.engines.gemini import SpendingMeter
from jobhelper.shared.spending import Limits, SpendGuard
from jobhelper.worker.usage import UsageFile


class Month:
    def __init__(self, folder: Path) -> None:
        self.now = datetime(2027, 1, 10, tzinfo=UTC)
        self.path = folder / "usage.json"
        self.config: GeminiConfig = load_worker_config(folder / "none.toml").gemini
        self.model = self.config.chat_model

    def guard(self, stop_qar: float = 5) -> SpendGuard:
        """A new one each time, like after a restart."""
        limits = Limits(stop_qar=stop_qar, is_free=False)
        store = UsageFile(self.path, lambda: self.now)
        return SpendGuard(store, self.config, lambda: limits, lambda: self.now)


@pytest.fixture
def month(tmp_path: Path) -> Month:
    return Month(tmp_path)


def test_the_limit_also_holds_after_a_restart(month: Month) -> None:
    def work() -> int:
        for calls in range(1_000):
            meter: SpendingMeter = month.guard()
            with suppress(EngineError):
                call = meter.begin("match", month.model, 50_000, 8_000, 10)
                meter.finish(call, 50_000, 8_000, 10)
                continue
            return calls
        raise AssertionError("The limit never stopped it")

    calls = work()
    with pytest.raises(EngineError) as stopped:
        month.guard().begin("match", month.model, 50_000, 8_000, 10)
    assert stopped.value.code == "usage_exhausted"
    totals = month.guard().totals()
    assert totals.calls == calls > 1
    assert totals.micro_usd <= month.guard().micro_usd(5)


def test_the_real_use_replaces_the_highest_possible(month: Month) -> None:
    guard = month.guard()
    call = guard.begin("match", month.model, 100_000, 30_000, 10)
    highest = guard.totals().micro_usd
    assert month.guard().totals().micro_usd == highest, "it is saved before the call"
    guard.finish(call, 1_000, 200, 0)
    assert 0 < guard.totals().micro_usd < highest
    guard.cancel(guard.begin("match", month.model, 1_000, 200, 0))
    assert guard.totals().calls == 1


def test_a_new_month_starts_at_zero(month: Month) -> None:
    guard = month.guard()
    guard.finish(guard.begin("match", month.model, 1_000, 200, 0), 1_000, 200, 0)
    month.now += timedelta(days=30)
    assert month.guard().totals().calls == 0
    month.now += timedelta(days=500)
    guard.begin("match", month.model, 1_000, 200, 0)
    assert month.path.read_text().count('"at"') == 1, "old entries are dropped"


def test_a_damaged_file_stops_paid_calls(month: Month) -> None:
    month.path.write_text("not json")
    with pytest.raises(EngineError, match=r"usage\.json"):
        month.guard().begin("match", month.model, 1_000, 200, 0)
    assert month.path.read_text() == "not json"


def test_nothing_starts_with_a_limit_of_zero(month: Month) -> None:
    with pytest.raises(EngineError):
        month.guard(0).begin("match", month.model, 1, 1, 0)

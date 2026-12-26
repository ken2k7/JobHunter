"""The spending guard (SPEC.md Sections 12.5 and 21.1)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.app.services.spend import UsageTable
from jobhelper.shared.config import (
    GeminiConfig,
    ModelPrice,
    load_app_config,
    load_worker_config,
)
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.engines.gemini import GeminiChat, SpendingMeter
from jobhelper.shared.spending import Limits, SpendGuard, Totals, Use, cost, month_start, next_month
from tests.integration.app_tools import AppUnderTest, running_app

LARGE, SMALL = "gemini-4-hydrogen", "gemini-3.5-flash-lite"


class Clock:
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def config(tmp_path: Path) -> GeminiConfig:
    return load_app_config(tmp_path / "none.toml").gemini


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, config: GeminiConfig, clock: Clock) -> Iterator[AppUnderTest]:
    with running_app(tmp_path, gemini=config, clock=clock) as made:
        yield made


def guard_of(app: AppUnderTest, stop: float = 20, *, is_free: bool = False) -> SpendGuard:
    clock = app.state.clock
    return SpendGuard(
        UsageTable(app.state.db, clock), app.state.gemini, lambda: Limits(stop, is_free), clock
    )


def spend(app: AppUnderTest, qar: float) -> None:
    """Adds one use with exactly this cost."""
    guard = app.state.spending.guard
    use = Use("chat", LARGE, 0, 0, 0, guard.micro_usd(qar))
    assert UsageTable(app.state.db, app.state.clock).reserve(
        use, month_start(app.state.clock()), 10**12
    )


def test_the_engine_accepts_the_guard(app: AppUnderTest) -> None:
    meter: SpendingMeter = guard_of(app)
    assert GeminiChat("key", LARGE, meter)


def test_prices_and_limits_come_from_the_settings_file(config: GeminiConfig) -> None:
    assert config.chat_model == LARGE
    assert config.prices[LARGE] == ModelPrice(input=1.5, output=7.5, search=0.014)
    assert config.prices[SMALL] == ModelPrice(input=0.3, output=2.5, search=0.014)
    assert (config.warning_qar, config.stop_qar, config.qar_per_usd) == (15, 20, 3.64)


def test_the_worker_uses_the_same_prices_but_may_not_spend(
    tmp_path: Path, config: GeminiConfig
) -> None:
    gemini = load_worker_config(tmp_path / "none.toml").gemini
    assert gemini.prices == config.prices
    assert gemini.stop_qar == 0


def test_cost_is_exact_and_rounds_up(config: GeminiConfig) -> None:
    assert cost(config.prices[LARGE], 1_000_000, 0, 0) == 1_500_000
    assert cost(config.prices[LARGE], 0, 1_000_000, 0) == 7_500_000
    assert cost(config.prices[LARGE], 0, 0, 3) == 42_000
    assert cost(config.prices[SMALL], 1, 0, 0) == 1  # 0.3 of a millionth is not nothing.


def test_the_real_use_replaces_the_estimate(app: AppUnderTest) -> None:
    guard = guard_of(app)
    call = guard.begin("chat", LARGE, 10_000, 4_096, 0)
    assert guard.totals() == Totals(1, 10_000, 4_096, 0, 45_720)
    guard.finish(call, 2_000, 300, 0)
    assert guard.totals() == Totals(1, 2_000, 300, 0, 5_250)


def test_without_a_report_the_higher_amount_stays(app: AppUnderTest) -> None:
    guard = guard_of(app)
    guard.begin("chat", LARGE, 10_000, 4_096, 0)
    assert guard_of(app).totals().micro_usd == 45_720  # Also after a new start.


def test_a_refused_call_costs_nothing(app: AppUnderTest) -> None:
    guard = guard_of(app)
    guard.cancel(guard.begin("chat", LARGE, 10_000, 4_096, 2))
    assert guard.totals() == Totals()


@given(st.lists(st.tuples(st.integers(0, 200_000), st.integers(0, 33_000), st.integers(0, 10))))
def test_the_limit_is_never_passed(calls: list[tuple[int, int, int]]) -> None:
    class Memory:
        def __init__(self) -> None:
            self.uses: list[Use] = []

        def reserve(self, use: Use, since: datetime, most: int) -> int | None:
            if sum(u.micro_usd for u in self.uses) + use.micro_usd > most:
                return None
            self.uses.append(use)
            return len(self.uses) - 1

        def correct(self, number: int, use: Use) -> None:
            self.uses[number] = use

        def remove(self, number: int) -> None: ...

        def totals(self, since: datetime) -> Totals:
            return Totals(micro_usd=sum(u.micro_usd for u in self.uses))

    prices = {LARGE: ModelPrice(input=1.5, output=7.5, search=0.014)}
    guard = SpendGuard(Memory(), GeminiConfig(prices=prices), lambda: Limits(2, False))
    for tokens, output, searches in calls:
        with suppress(EngineError):
            guard.finish(
                guard.begin("chat", LARGE, tokens, output, searches), tokens, output // 2, searches
            )
        assert guard.qar(guard.totals().micro_usd) <= 2


def test_two_calls_at_the_same_time_cannot_both_take_the_last_money(app: AppUnderTest) -> None:
    # One call can cost 0.17 QAR, so only one fits.
    guard = guard_of(app, stop=0.2)
    results: list[str] = []
    ready = threading.Barrier(6)

    def call() -> None:
        ready.wait()
        try:
            guard.begin("chat", LARGE, 10_000, 4_096, 0)
            results.append("started")
        except EngineError as error:
            results.append(error.code)

    threads = [threading.Thread(target=call) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(results) == ["started", *["usage_exhausted"] * 5]


def test_a_limit_of_zero_allows_only_the_free_tier(app: AppUnderTest) -> None:
    with pytest.raises(EngineError, match="usage_exhausted"):
        guard_of(app, stop=0).begin("chat", SMALL, 10, 10, 0)
    free = guard_of(app, stop=0, is_free=True)
    free.finish(free.begin("chat", SMALL, 10, 10, 0), 7, 5, 0)
    assert free.totals() == Totals(1, 7, 5, 0, 0)


def test_a_model_without_a_price_is_refused(app: AppUnderTest) -> None:
    with pytest.raises(EngineError, match="price") as caught:
        guard_of(app).begin("chat", "gemini-new", 10, 10, 0)
    assert caught.value.code == "unknown"
    guard_of(app, is_free=True).begin("chat", "gemini-new", 10, 10, 0)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows can't change it for one test")
def test_the_month_starts_at_midnight_where_dad_is(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "TZ", "Asia/Qatar")
    time.tzset()
    try:
        assert month_start(datetime(2026, 12, 26, tzinfo=UTC)) == datetime(
            2026, 11, 30, 21, tzinfo=UTC
        )
        # In Doha it is already January.
        late = datetime(2026, 12, 31, 21, 30, tzinfo=UTC)
        assert month_start(late) == datetime(2026, 12, 31, 21, tzinfo=UTC)
        assert next_month(late) == date(2027, 2, 1)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_new_month_starts_at_zero(app: AppUnderTest, clock: Clock) -> None:
    spend(app, 19.9)
    assert app.client.get("/api/spend").json()["state"] == "stopped"
    clock.now = datetime(2027, 1, 2, tzinfo=UTC)
    info = app.client.get("/api/spend").json()
    assert (info["state"], info["used_qar"], info["questions"]) == ("ok", 0, 0)


# --- What Dad sees ---


def test_the_warning_and_the_stop(app: AppUnderTest) -> None:
    info = app.client.get("/api/spend").json()
    assert info == {
        "state": "ok",
        "is_free": False,
        "used_qar": 0,
        "warning_qar": 15,
        "stop_qar": 20,
        "questions": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "starts_again_on": "2027-01-01",
    }
    spend(app, 14.9)
    assert app.client.get("/api/spend").json()["state"] == "ok"
    spend(app, 0.2)
    info = app.client.get("/api/spend").json()
    assert (info["state"], info["used_qar"]) == ("warning", 15.1)
    spend(app, 4.88)
    assert app.client.get("/api/spend").json()["state"] == "stopped"


def test_the_limits_can_be_changed(app: AppUnderTest) -> None:
    def change(**fields: object) -> int:
        return app.client.put("/api/settings", json=fields).status_code

    spend(app, 12)
    assert change(chat_warning_qar=5, chat_stop_qar=10) == 200
    assert app.client.get("/api/spend").json()["state"] == "stopped"
    assert change(chat_warning_qar=11) == 422
    assert change(chat_stop_qar=-1) == 422
    assert change(chat_stop_qar=1001) == 422
    assert change(chat_free_tier=True) == 200
    assert app.client.get("/api/spend").json()["state"] == "ok"
    assert change(chat_model=SMALL) == 200
    assert app.state.spending.model == SMALL
    assert change(chat_model="gemini-unknown") == 422

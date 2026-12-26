"""This month's Gemini use on this laptop (SPEC.md Section 12.5)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from jobhelper.app.db.store import Database
from jobhelper.app.errors import ApiError, FieldProblem
from jobhelper.app.services.settings import Settings
from jobhelper.shared.config import GeminiConfig
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.models import utc_now, utc_text
from jobhelper.shared.spending import Limits, SpendGuard, Totals, Use, next_month

# What a short question reserves. If this does not fit any more, the chat is stopped.
SMALL_QUESTION = (4_000, 4_096)


class SpendInfo(BaseModel):
    state: Literal["ok", "warning", "stopped"]
    is_free: bool
    used_qar: float
    warning_qar: float
    stop_qar: float
    questions: int
    input_tokens: int
    output_tokens: int
    starts_again_on: date


class UsageTable:
    """The ``ai_usage`` table. It holds numbers only, never text."""

    def __init__(self, db: Database, clock: Callable[[], datetime] = utc_now) -> None:
        self._db = db
        self._clock = clock

    def reserve(self, use: Use, since: datetime, most: int) -> int | None:
        with self._db.writing() as connection:
            spent = connection.execute(
                "SELECT COALESCE(SUM(cost_micro_usd), 0) AS spent FROM ai_usage "
                "WHERE created_at >= ?",
                (utc_text(since),),
            ).fetchone()["spent"]
            if use.micro_usd and spent + use.micro_usd > most:
                return None
            row = connection.execute(
                "INSERT INTO ai_usage (task, provider, model, input_tokens, output_tokens, "
                "search_count, cost_micro_usd, created_at) VALUES (?, 'gemini', ?, ?, ?, ?, ?, ?)",
                (
                    use.task,
                    use.model,
                    use.input_tokens,
                    use.output_tokens,
                    use.searches,
                    use.micro_usd,
                    utc_text(self._clock()),
                ),
            )
            return row.lastrowid

    def correct(self, number: int, use: Use) -> None:
        with self._db.writing() as connection:
            connection.execute(
                "UPDATE ai_usage SET input_tokens = ?, output_tokens = ?, search_count = ?, "
                "cost_micro_usd = ? WHERE id = ?",
                (use.input_tokens, use.output_tokens, use.searches, use.micro_usd, number),
            )

    def remove(self, number: int) -> None:
        with self._db.writing() as connection:
            connection.execute("DELETE FROM ai_usage WHERE id = ?", (number,))

    def totals(self, since: datetime) -> Totals:
        with self._db.reading() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS given, "
                "COALESCE(SUM(output_tokens), 0) AS made, "
                "COALESCE(SUM(search_count), 0) AS searches, "
                "COALESCE(SUM(cost_micro_usd), 0) AS cost FROM ai_usage WHERE created_at >= ?",
                (utc_text(since),),
            ).fetchone()
        return Totals(row["calls"], row["given"], row["made"], row["searches"], row["cost"])


class Spending:
    """The limits that were chosen in Settings, and what was used."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        config: GeminiConfig,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._settings = settings
        self._config = config
        self._clock = clock
        self.guard = SpendGuard(UsageTable(db, clock), config, self._limits, clock)

    def _limits(self) -> Limits:
        _, stop, is_free = self._chosen()
        return Limits(stop, is_free)

    def _chosen(self) -> tuple[float, float, bool]:
        saved = self._settings.read()
        return (
            self._config.warning_qar if saved.chat_warning_qar is None else saved.chat_warning_qar,
            self._config.stop_qar if saved.chat_stop_qar is None else saved.chat_stop_qar,
            self._config.free_tier if saved.chat_free_tier is None else saved.chat_free_tier,
        )

    @property
    def model(self) -> str:
        return self._settings.read().chat_model or self._config.chat_model

    @property
    def models(self) -> list[str]:
        """What can be chosen: every model with a known price."""
        return list(self._config.prices)

    def info(self) -> SpendInfo:
        warning, stop, is_free = self._chosen()
        totals = self.guard.totals()
        used = self.guard.qar(totals.micro_usd)
        try:
            has_room = self.guard.has_room_for(self.model, *SMALL_QUESTION)
        except EngineError:
            has_room = True  # A model without a price is another problem, with its own message.
        return SpendInfo(
            state="stopped"
            if not is_free and not has_room
            else "warning"
            if not is_free and used >= warning
            else "ok",
            is_free=is_free,
            used_qar=used,
            warning_qar=warning,
            stop_qar=stop,
            questions=totals.calls,
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            starts_again_on=next_month(self._clock()),
        )

    def check(self, warning_qar: float | None, stop_qar: float | None) -> None:
        """Before new limits are saved. ``None`` means that this one stays."""
        warning, stop, _ = self._chosen()
        if (warning if warning_qar is None else warning_qar) > (
            stop if stop_qar is None else stop_qar
        ):
            raise ApiError(
                "invalid_input",
                "The warning can't be higher than the stop.",
                status=422,
                fields=[FieldProblem(path="chat_warning_qar", problem="above_stop")],
            )

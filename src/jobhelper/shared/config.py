"""Settings files: shipped defaults, then the user's own file on top."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from jobhelper.shared.engines.mock import Scenario
from jobhelper.shared.models import Contract
from jobhelper.shared.paths import resource_folder

APP_DEFAULTS = "app.default.toml"
WORKER_DEFAULTS = "worker.default.toml"


class ConfigError(ValueError):
    """The settings file has a mistake. The message names the setting, not its value."""


class EngineConfig(Contract):
    name: Literal["mock", "claude", "codex", "gemini"] = "mock"
    scenario: Scenario = "success"
    model: str = ""
    effort: str = ""


class LimitsConfig(Contract):
    batch_minutes: Annotated[float, Field(gt=0, le=600)] = 180
    ai_calls: Annotated[int, Field(ge=1, le=500)] = 180
    ai_call_minutes: Annotated[float, Field(gt=0, le=60)] = 10
    batches_per_day: Annotated[int, Field(ge=1, le=20)] = 2


class SourcesConfig(Contract):
    employers: bool = True
    web_research: bool = True
    linkedin_descriptions: bool = True


Price = Annotated[float, Field(ge=0, le=1000)]


class ModelPrice(Contract):
    """US dollars for a million tokens, and for one search."""

    input: Price
    output: Price
    search: Price = 0


class GeminiConfig(Contract):
    """Names and prices are here and not in the code, because Google changes them."""

    chat_model: str = ""
    low_cost_model: str = ""
    qar_per_usd: Annotated[float, Field(gt=0, le=100)] = 3.64
    warning_qar: Annotated[float, Field(ge=0, le=1000)] = 15
    stop_qar: Annotated[float, Field(ge=0, le=1000)] = 20
    free_tier: bool = False
    prices: dict[str, ModelPrice] = Field(default_factory=dict)


class WorkerConfig(Contract):
    exchange_folder: str = ""
    automatic: bool = True
    engine: EngineConfig = EngineConfig()
    gemini: GeminiConfig = GeminiConfig()
    limits: LimitsConfig = LimitsConfig()
    boards: dict[str, bool] = Field(default_factory=dict)
    adapters: dict[str, bool] = Field(default_factory=dict)
    sources: SourcesConfig = SourcesConfig()


class AppConfig(Contract):
    """Only what is needed before the database opens. The rest is changed inside the app."""

    files_folder: str = ""
    gemini: GeminiConfig = GeminiConfig()


def merge(base: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in changes.items():
        old = result.get(key)
        both_tables = isinstance(old, dict) and isinstance(value, dict)
        result[key] = merge(old, value) if both_tables else value  # type: ignore[arg-type]
    return result


def read_settings(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path.name} cannot be read. Check it for typing mistakes.") from error


def shipped_settings(name: str) -> dict[str, Any]:
    return read_settings(resource_folder("config") / name)


def _load[ModelT: Contract](
    kind: type[ModelT], defaults: str, user_file: Path, changes: dict[str, Any] | None
) -> ModelT:
    # Both programs use the same model names and prices.
    data = {"gemini": shipped_settings(APP_DEFAULTS)["gemini"]}
    data = merge(data, shipped_settings(defaults))
    data = merge(merge(data, read_settings(user_file)), changes or {})
    try:
        return kind.model_validate(data)
    except ValidationError as error:
        names = sorted({".".join(map(str, e["loc"])) for e in error.errors()})
        raise ConfigError(f"Check these settings: {', '.join(names)}") from None


def load_worker_config(user_file: Path, changes: dict[str, Any] | None = None) -> WorkerConfig:
    return _load(WorkerConfig, WORKER_DEFAULTS, user_file, changes)


def load_app_config(user_file: Path, changes: dict[str, Any] | None = None) -> AppConfig:
    return _load(AppConfig, APP_DEFAULTS, user_file, changes)

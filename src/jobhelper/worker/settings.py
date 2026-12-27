"""Saves settings from the worker window in the Helper's own config.toml (Section 10.1).

The file holds only what differs from ``config/worker.default.toml``, so better defaults in a
later version still reach the Helper.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jobhelper.shared.config import (
    WORKER_DEFAULTS,
    ConfigError,
    WorkerConfig,
    load_worker_config,
    merge,
    read_settings,
    shipped_settings,
)
from jobhelper.shared.paths import write_atomic

_HEADER = "# Your changes to the settings of Job Helper Worker. The window writes this file.\n"
_PLAIN_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _text(value: str) -> str:
    # The escapes of JSON are also right in TOML. Only TOML forbids a plain DEL character.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007F")


def _key(name: str) -> str:
    return name if _PLAIN_KEY.fullmatch(name) else _text(name)


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, list):
        return f"[{', '.join(_value(item) for item in value)}]"
    raise ConfigError(f"A setting cannot be saved: {type(value).__name__}")


def to_toml(data: dict[str, Any], path: tuple[str, ...] = ()) -> str:
    """Python can read TOML but not write it. This covers everything that settings use."""
    lines = [f"{_key(k)} = {_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    if path and (lines or not data):
        lines.insert(0, f"[{'.'.join(map(_key, path))}]")
    text = "".join(f"{line}\n" for line in lines)
    for name, table in data.items():
        if isinstance(table, dict):
            part = to_toml(table, (*path, name))
            text += f"\n{part}" if text and not part.startswith("\n") else part
    return text


def _differences(wanted: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, value in wanted.items():
        default = defaults.get(name)
        if isinstance(value, dict):
            inner = _differences(value, default if isinstance(default, dict) else {})
            if inner:
                result[name] = inner
        elif name not in defaults or value != default:
            result[name] = value
    return result


def save_settings(user_file: Path, changes: dict[str, Any]) -> WorkerConfig:
    """Check everything first. A wrong value changes nothing."""
    config = load_worker_config(user_file, changes)
    wanted = merge(read_settings(user_file), changes)
    text = _HEADER + to_toml(_differences(wanted, shipped_settings(WORKER_DEFAULTS)))
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ConfigError("This name has characters that cannot be saved.") from error
    user_file.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(user_file, data)
    return config


def join_app(user_file: Path, exchange: Path) -> None:
    """The app on the same laptop brings its own folder, and the first time also Claude.

    Later the AI stays as the Helper chose it. Sample data is the default, so it is not in the file.
    """
    saved = read_settings(user_file)
    if saved.get("exchange_folder") == str(exchange):
        return
    changes: dict[str, Any] = {"exchange_folder": str(exchange)}
    if "name" not in saved.get("engine", {}):
        changes["engine"] = {"name": "claude"}
    save_settings(user_file, changes)


# The shared folder is missing here on purpose. Only the folder dialog can choose it.
_CHANGED_IN_WINDOW = {
    *("automatic", "engine.name", "gemini.stop_qar"),
    *("limits.batch_minutes", "limits.ai_calls", "limits.ai_call_minutes"),
    "limits.batches_per_day",
}
_SWITCHES = ("boards", "adapters", "sources")


def change_from_window(path: str, value: Any) -> dict[str, Any]:
    """One control of the page, as a change for ``save_settings``."""
    table, _, name = path.partition(".")
    known = shipped_settings(WORKER_DEFAULTS)
    is_switch = table in _SWITCHES and name in known[table]
    if is_switch or path == "automatic":
        allowed = isinstance(value, bool)
    elif path == "engine.name":
        allowed = isinstance(value, str)
    else:
        number = isinstance(value, int | float) and not isinstance(value, bool)
        allowed = path in _CHANGED_IN_WINDOW and number
    if not allowed:
        raise ConfigError("This setting cannot be changed here.")
    return {table: {name: value}} if name else {table: value}

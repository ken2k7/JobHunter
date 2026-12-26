"""Runs OpenAI's Codex program, signed in with the Helper's ChatGPT account (Section 12.3).

Codex gets every tool that could touch this computer switched off, because the text of a job
page can contain hostile instructions. The app never reads the folder where Codex keeps its
sign-in. Error messages from Codex can quote private text, so only our own words leave here.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from jobhelper.shared.engines.base import (
    AIResult,
    AITask,
    CancelToken,
    EngineError,
    EngineErrorCode,
    EngineHealth,
)
from jobhelper.shared.logging import log_event

CHECK_SECONDS = 20.0
STOP_SECONDS = 5.0
TURNED_OFF = (
    "shell_tool",
    "unified_exec",
    "view_image",
    "image_generation",
    "browser_use",
    "apps",
    "plugins",
    "hooks",
)
# With one of these, Codex could charge a paid account instead of using the ChatGPT plan.
PAID_KEYS = frozenset({"OPENAI_API_KEY", "CODEX_API_KEY"})
SYSTEM_FOLDERS = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))
# The shell did not find the program, or Codex did not find Node.js.
_NOT_FOUND_CODES = frozenset({126, 127, 9009})
# Windows runs codex.cmd through its command line, which gives these a meaning of their own.
_SPECIAL_FOR_CMD = re.compile(r'[&|<>^%"\r\n]')

# The first match wins. The words come from the source code of Codex 0.180.0.
_REASONS: tuple[tuple[str, EngineErrorCode, str], ...] = (
    (
        r"usage limit|out of credits|spend cap|spend limit|quota exceeded",
        "usage_exhausted",
        "The ChatGPT account has used up its Codex limit.",
    ),
    (
        r"not logged in|sign(ing)? in again|log in again|status:? 401",
        "not_signed_in",
        "Codex is not signed in.",
    ),
    (r"cloudflare", "network", "The connection was refused. A VPN can cause this."),
    (
        r"status:? 403|workspace admin|for your workspace|with your chatgpt plan",
        "blocked_by_admin",
        "This ChatGPT account may not use Codex.",
    ),
    (
        r"status:? 429|too many requests|rate limit|at capacity|capacity is un|high demand",
        "rate_limited",
        "Codex is busy.",
    ),
    (
        r"^error: (unexpected argument|invalid value)|unknown feature flag|"
        r"missing optional dependency",
        "not_installed",
        "This version of Codex does not work with Job Helper. Install the newest one.",
    ),
    (
        r"stream disconnected|connection failed|reading the server response|reconnecting|"
        r"timed out|network|status:? 5\d\d",
        "network",
        "Codex could not reach its server.",
    ),
    (
        r"model\b.*\b(not supported|not exist|not found|no access)",
        "unknown",
        "This account cannot use the chosen model.",
    ),
)
_RETRY_TIME = re.compile(
    r"try again at (?:([a-z]{3}) (\d{1,2})(?:st|nd|rd|th), (\d{4}) )?(\d{1,2}):(\d{2}) ([ap])m",
    re.IGNORECASE,
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


@dataclass(frozen=True)
class _Finished:
    exit_code: int
    stdout: bytes
    stderr: bytes


@dataclass
class _Events:
    """What the app needs from the events. Codex may add new types, which are ignored."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    searches: int = 0
    failure: str = ""
    last_error: str = ""  # Can also be a notice that Codex is trying again.


class CodexEngine:
    name = "codex"

    def __init__(self, empty_folder: Path, model: str = "", effort: str = "") -> None:
        self._empty_folder = empty_folder.absolute()
        self._model = model
        self._effort = effort
        self._one_at_a_time = asyncio.Lock()

    async def check(self) -> EngineHealth:
        """Does not wait for a running task, so a connection test always answers quickly."""
        try:
            async with asyncio.timeout(CHECK_SECONDS):
                version = await self._ask("--version")
                status = await self._ask("login", "status")
        except EngineError as error:
            return EngineHealth(ready=False, code=error.code, detail=error.detail)
        except TimeoutError:
            return EngineHealth(ready=False, code="timeout", detail="Codex did not answer.")
        if re.search(r"api key|bedrock", status, re.IGNORECASE):
            return EngineHealth(
                ready=False,
                code="not_signed_in",
                detail="Codex uses a paid key. Sign in with ChatGPT instead.",
            )
        number = re.search(r"\d+\.\d+\.\d+", version)
        return EngineHealth(ready=True, detail=f"Codex {number[0] if number else ''}".strip())

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        async with self._one_at_a_time:
            cancel.raise_if_cancelled()
            # A virus scanner can hold a file for a moment. That must not lose the answer.
            with tempfile.TemporaryDirectory(
                prefix="jobhelper-", ignore_cleanup_errors=True
            ) as private:
                schema, answer = Path(private) / "schema.json", Path(private) / "answer.json"
                schema.write_text(json.dumps(task.output_schema), encoding="utf-8")
                finished = await self._start(
                    self._arguments(task, schema, answer), task.prompt.encode("utf-8")
                )
                events = _read_events(finished.stdout)
                if finished.exit_code != 0:
                    error = _explain(finished, events)
                    log_event(
                        "codex_failed",
                        task=task.name,
                        code=error.code,
                        exit_code=finished.exit_code,
                    )
                    raise error
                data = _read_answer(answer)
        return AIResult(
            data=data,
            model=self._model or None,
            input_tokens=events.input_tokens,
            output_tokens=events.output_tokens,
            search_count=events.searches,
        )

    def _arguments(self, task: AITask, schema: Path, answer: Path) -> list[str]:
        arguments = [
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
        ]
        for tool in TURNED_OFF:
            arguments += ["--disable", tool]
        arguments += ["--web-search", "live" if task.allow_web else "disabled"]
        arguments += ["-s", "read-only", "-C", str(self._empty_folder)]
        if self._model:
            arguments += ["--model", self._model]
        if self._effort:
            arguments += ["--effort", self._effort]
        arguments += ["--output-schema", str(schema), "--json", "-o", str(answer)]
        return [*arguments, "-"]  # Read the prompt from standard input.

    async def _ask(self, *arguments: str) -> str:
        finished = await self._start(arguments)
        if finished.exit_code != 0:
            raise _explain(finished, _Events())
        return (finished.stdout + finished.stderr).decode("utf-8", "replace")

    async def _start(self, arguments: Sequence[str], text: bytes = b"") -> _Finished:
        program = _find_program()
        if program.suffix.lower() in {".cmd", ".bat"} and any(
            _SPECIAL_FOR_CMD.search(part) for part in (str(program), *arguments)
        ):
            raise EngineError("unknown", "A folder name has a character that Windows cannot use.")
        self._empty_folder.mkdir(parents=True, exist_ok=True)
        try:
            process = await asyncio.create_subprocess_exec(
                program,
                *arguments,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self._empty_folder,
                env=_environment(program),
                **_start_options(),
            )
        except OSError:
            raise EngineError("not_installed", "Codex could not be started.") from None
        try:
            stdout, stderr = await process.communicate(text)
        except BaseException:  # Mostly a timeout or a cancelled search.
            await _stop_tree(process)
            raise
        return _Finished(process.returncode or 0, stdout, stderr)


def _start_options() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}  # A group of its own, so that all of it can be stopped.


async def _stop_tree(process: asyncio.subprocess.Process) -> None:
    """Codex starts other programs. Stopping only the first one would leave them running."""
    if sys.platform == "win32":
        if process.returncode is None:
            taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(
                    [taskkill, "/T", "/F", "/PID", str(process.pid)],
                    capture_output=True,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=STOP_SECONDS,
                )
    else:
        with suppress(ProcessLookupError, PermissionError):  # It has already ended.
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):  # Closes the pipes.
        await asyncio.wait_for(process.communicate(), STOP_SECONDS)


def _newest_windows_path() -> list[Path]:
    """A program that is open keeps its old PATH, so ask Windows for the one of today."""
    if sys.platform != "win32":
        return []
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            saved = winreg.ExpandEnvironmentStrings(str(winreg.QueryValueEx(key, "Path")[0]))
    except OSError:
        return []
    return [Path(part) for part in saved.split(";") if part.strip()]


def _usual_folders() -> list[Path]:
    """Where installers put programs. An app started from Finder gets a very short PATH, and on
    Windows a program that was installed a moment ago is not on it yet."""
    home = Path.home()
    if sys.platform == "win32":
        programs = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        npm = home / "AppData" / "Roaming" / "npm"
        return [*_newest_windows_path(), npm, Path(programs, "nodejs")]

    def version(folder: Path) -> list[int]:
        return [int(part) for part in re.findall(r"\d+", folder.parent.name)]

    nvm = (home / ".nvm" / "versions" / "node").glob("v*/bin")
    return [
        *SYSTEM_FOLDERS,
        home / ".npm-global" / "bin",
        home / ".local" / "bin",
        *sorted(nvm, key=version, reverse=True),
    ]


def _search_path(*first: Path) -> str:
    known = os.environ.get("PATH", "")
    parts = [*map(str, first), *known.split(os.pathsep), *map(str, _usual_folders())]
    return os.pathsep.join(part for part in parts if part)


def _find_program() -> Path:
    found = shutil.which("codex", path=_search_path())
    if found is None:
        raise EngineError("not_installed", "Codex is not installed.")
    return Path(found)


def _environment(program: Path) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if name.upper() not in PAID_KEYS}
    # npm's codex needs Node.js, which is usually in the same folder.
    return {**kept, "PATH": _search_path(program.parent)}


def _read_events(stdout: bytes) -> _Events:
    events = _Events()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        match event:
            case {
                "type": "turn.completed",
                "usage": {"input_tokens": int(read), "output_tokens": int(written)},
            }:
                events.input_tokens = (events.input_tokens or 0) + read
                events.output_tokens = (events.output_tokens or 0) + written
            case {"type": "item.completed", "item": {"type": "web_search"}}:
                events.searches += 1
            case {"type": "turn.failed", "error": {"message": str(message)}}:
                events.failure = message
            case {"type": "error", "message": str(message)}:
                events.last_error = message
    return events


def _read_answer(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise EngineError("invalid_output", "Codex returned no usable answer.")
    return data


def _explain(finished: _Finished, events: _Events) -> EngineError:
    """Choose the error code. The text itself is dropped, because it can quote private data."""
    if finished.exit_code in _NOT_FOUND_CODES:
        return EngineError("not_installed", "Codex or Node.js was not found.")
    for text in (events.failure, events.last_error, finished.stderr.decode("utf-8", "replace")):
        for pattern, code, detail in _REASONS:
            if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
                when = _retry_time(text, datetime.now(UTC)) if code == "usage_exhausted" else None
                return EngineError(code, detail, retry_at=when)
    return EngineError("unknown", f"Codex stopped with exit code {finished.exit_code}.")


def _retry_time(text: str, now: datetime) -> datetime | None:
    """Codex writes "try again at 3:05 PM", or a date and a time, in this computer's time zone."""
    found = _RETRY_TIME.search(text)
    if found is None:
        return None
    month, day, year, hour, minute, half = found.groups()
    try:
        local = now.astimezone().replace(tzinfo=None, second=0, microsecond=0)
        if month:
            local = local.replace(int(year), _MONTHS.index(month.lower()) + 1, int(day))
        local = local.replace(
            hour=int(hour) % 12 + (12 if half.lower() == "p" else 0), minute=int(minute)
        )
    except ValueError:
        return None
    # The seconds are cut off, so one more minute makes sure that the limit has really ended.
    when = local.astimezone(UTC) + timedelta(minutes=1)
    return when if when > now else None

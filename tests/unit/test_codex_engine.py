"""The Codex engine with a pretend ``codex`` program. The real one is never started."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared import programs
from jobhelper.shared.engines import codex
from jobhelper.shared.engines.base import AITask, CancelToken, EngineError, run_with_limits
from jobhelper.shared.engines.codex import CodexEngine
from jobhelper.shared.logging import configure_logging

PROMPT = 'Find jobs in "Doha" & São Paulo %PATH% $HOME `id`\nالدوحة 東京 <posting>'
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}
GOOD = {"title": 'Zażółć "gęślą" jaźń'}
USAGE = {
    "type": "turn.completed",
    "usage": {
        "input_tokens": 1200,
        "cached_input_tokens": 1000,
        "output_tokens": 340,
        "reasoning_output_tokens": 300,
    },
}
SEARCH = {"type": "item.completed", "item": {"id": "1", "type": "web_search", "query": "x"}}

# Does what plan.json says, and writes down how it was called.
PROGRAM = r"""
import json, os, subprocess, sys, time
from pathlib import Path

here = Path(os.environ["PRETEND_FOLDER"])
plan = json.loads((here / "plan.json").read_text("utf-8"))
arguments = sys.argv[1:]
if arguments in (["--version"], ["login", "status"]):
    answer = plan["version" if arguments == ["--version"] else "status"]
    sys.stderr.write(answer["text"] + "\n")
    time.sleep(answer.get("seconds", 0))
    sys.exit(answer["code"])
schema = Path(arguments[arguments.index("--output-schema") + 1])
answer = Path(arguments[arguments.index("-o") + 1])
call = {
    "arguments": arguments,
    "prompt": sys.stdin.buffer.read().decode("utf-8"),
    "schema": json.loads(schema.read_text("utf-8")),
    "private": str(answer.parent),
    "folder": os.getcwd(),
    "environment": dict(os.environ),
}
with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(call) + "\n")
if plan["grandchild"]:
    # It ends by itself after a while, in case a test fails to stop it.
    code = "import sys, time\nfor _ in range(2000):\n open(sys.argv[1], 'a').write('.')"
    code += "\n time.sleep(0.02)"
    subprocess.Popen([sys.executable, "-S", "-c", code, str(here / "alive.txt")])
time.sleep(plan["seconds"])
for line in plan["output"]:
    sys.stdout.buffer.write((line + "\n").encode("utf-8"))
sys.stderr.write(plan["problem"])
if plan["answer"] is not None:
    answer.write_text(plan["answer"], encoding="utf-8")
sys.exit(plan["code"])
"""


@pytest.fixture(scope="module")
def shim(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Made only once, because macOS examines every new program before its first start."""
    folder = tmp_path_factory.mktemp("program folder")
    script = folder / "pretend.py"
    script.write_text(PROGRAM, encoding="utf-8")
    if sys.platform == "win32":
        program = folder / "codex.cmd"
        program.write_text(f'@"{sys.executable}" -S "{script}" %*\r\n', encoding="utf-8")
    else:
        program = folder / "codex"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "{script}" "$@"\n')
        program.chmod(0o755)
    return program


class PretendCodex:
    """The plan and the calls of one test."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.plan: dict[str, Any] = {
            "version": {"text": "codex-cli 0.180.0", "code": 0},
            "status": {"text": "Logged in using ChatGPT", "code": 0},
            "output": [],
            "problem": "",
            "answer": json.dumps(GOOD, ensure_ascii=False),
            "code": 0,
            "seconds": 0,
            "grandchild": False,
        }
        folder.mkdir()
        self.set()

    def set(self, *events: dict[str, Any] | str, **changes: Any) -> None:
        if events:
            changes["output"] = [e if isinstance(e, str) else json.dumps(e) for e in events]
        self.plan |= changes
        (self.folder / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    @property
    def calls(self) -> list[dict[str, Any]]:
        lines = (self.folder / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]


@pytest.fixture(autouse=True)
def only_the_pretend_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """This computer may have a real Codex. These tests must never find it or its sign-in."""
    home = tmp_path / "home"
    monkeypatch.setattr(programs, "SYSTEM_FOLDERS", ())
    for name in ("HOME", "USERPROFILE", "PROGRAMFILES", "CODEX_HOME"):
        monkeypatch.setenv(name, str(home))
    system = Path(os.environ.get("SYSTEMROOT", "/usr")) / ("System32" if os.name == "nt" else "bin")
    monkeypatch.setenv("PATH", str(system))


@pytest.fixture
def pretend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> PretendCodex:
    monkeypatch.setenv("PRETEND_FOLDER", str(tmp_path / "pretend"))
    return PretendCodex(tmp_path / "pretend")


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch, pretend: PretendCodex, shim: Path) -> PretendCodex:
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    return pretend


@pytest.fixture
def engine(tmp_path: Path) -> CodexEngine:
    return CodexEngine(tmp_path / "empty")


def task(**changes: Any) -> AITask:
    return AITask(name="score_jobs", prompt=PROMPT, output_schema=SCHEMA, **changes)


async def fail(engine: CodexEngine, **changes: Any) -> EngineError:
    with pytest.raises(EngineError) as caught:
        await engine.run(task(**changes), CancelToken())
    return caught.value


# --- A normal call ------------------------------------------------------------------------------


async def test_the_exact_arguments(
    program: PretendCodex, engine: CodexEngine, tmp_path: Path
) -> None:
    await engine.run(task(), CancelToken())
    [call] = program.calls
    private = Path(call["private"])
    assert call["arguments"] == [
        *("exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config"),
        *("--ignore-rules", "--disable", "shell_tool", "--disable", "unified_exec"),
        *("--disable", "view_image", "--disable", "image_generation"),
        *("--disable", "browser_use", "--disable", "apps", "--disable", "plugins"),
        *("--disable", "hooks", "--web-search", "disabled", "-s", "read-only"),
        *("-C", str(tmp_path / "empty"), "--output-schema", str(private / "schema.json")),
        *("--json", "-o", str(private / "answer.json"), "-"),
    ]
    assert Path(call["folder"]).samefile(tmp_path / "empty")
    assert list((tmp_path / "empty").iterdir()) == []
    assert not private.exists()


async def test_the_prompt_arrives_unchanged_and_outside_the_arguments(
    program: PretendCodex, engine: CodexEngine
) -> None:
    await engine.run(task(), CancelToken())
    [call] = program.calls
    assert call["prompt"] == PROMPT
    assert call["schema"] == SCHEMA
    assert "Doha" not in " ".join(call["arguments"])


async def test_the_empty_folder_can_be_given_as_a_short_path(
    program: PretendCodex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    await CodexEngine(Path("empty")).run(task(), CancelToken())
    assert Path(program.calls[0]["folder"]).samefile(tmp_path / "empty")
    assert Path(program.calls[0]["arguments"][-7]).is_absolute()


async def test_only_web_tasks_may_search(program: PretendCodex, engine: CodexEngine) -> None:
    await engine.run(task(allow_web=True), CancelToken())
    await engine.run(task(allow_web=False), CancelToken())
    modes = [c["arguments"][c["arguments"].index("--web-search") + 1] for c in program.calls]
    assert modes == ["live", "disabled"]


async def test_model_and_effort_are_optional(program: PretendCodex, tmp_path: Path) -> None:
    result = await CodexEngine(tmp_path / "empty", "some-model", "high").run(task(), CancelToken())
    arguments = program.calls[0]["arguments"]
    assert arguments[arguments.index("--model") + 1] == "some-model"
    assert arguments[arguments.index("--effort") + 1] == "high"
    assert arguments[-1] == "-"
    assert result.model == "some-model"


async def test_paid_keys_never_reach_codex(
    program: PretendCodex, engine: CodexEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("CODEX_API_KEY", "not-a-real-key")
    monkeypatch.setenv("SOMETHING_ELSE", "kept")
    await engine.run(task(), CancelToken())
    environment = program.calls[0]["environment"]
    assert "not-a-real-key" not in environment.values()
    assert environment["SOMETHING_ELSE"] == "kept"


async def test_answer_usage_and_searches(program: PretendCodex, engine: CodexEngine) -> None:
    program.set(
        {"type": "thread.started", "thread_id": "1"},
        {"type": "a.new.event", "usage": "?"},
        "not JSON",
        "[1]",
        SEARCH,
        SEARCH,
        {"type": "item.completed", "item": {"type": "agent_message", "text": "x" * 200_000}},
        USAGE,
    )
    result = await engine.run(task(allow_web=True), CancelToken())
    assert result.data == GOOD
    assert (result.input_tokens, result.output_tokens, result.search_count) == (1200, 340, 2)
    assert result.model is None


async def test_usage_is_unknown_without_its_event(
    program: PretendCodex, engine: CodexEngine
) -> None:
    result = await engine.run(task(), CancelToken())
    assert (result.input_tokens, result.output_tokens) == (None, None)


async def test_one_codex_at_a_time(program: PretendCodex, engine: CodexEngine) -> None:
    program.set(seconds=0.15)
    start = asyncio.get_running_loop().time()
    await asyncio.gather(*(engine.run(task(), CancelToken()) for _ in range(2)))
    assert asyncio.get_running_loop().time() - start >= 0.3


# --- Failures -----------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [None, "", '{"title": "cut o', "[1, 2]", "null"])
async def test_a_missing_or_broken_answer_is_invalid(
    program: PretendCodex, engine: CodexEngine, answer: str | None
) -> None:
    program.set(USAGE, answer=answer)
    assert (await fail(engine)).code == "invalid_output"


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("You’ve hit your usage limit. Try again later.", "usage_exhausted"),
        ("Your workspace is out of credits. Add credits to continue.", "usage_exhausted"),
        ("Quota exceeded. Check your plan and billing details.", "usage_exhausted"),
        ("Your access token could not be refreshed. Please sign in again.", "not_signed_in"),
        ("unexpected status 401 Unauthorized: SECRET, url: https://x", "not_signed_in"),
        ("unexpected status 403 Forbidden: SECRET, url: https://x", "blocked_by_admin"),
        ("To use Codex with your ChatGPT plan, upgrade to Plus: https://x", "blocked_by_admin"),
        ("Access blocked by Cloudflare. (status 403 Forbidden)", "network"),
        ("exceeded retry limit, last status: 429 Too Many Requests", "rate_limited"),
        ("Selected model is at capacity. Please try a different model.", "rate_limited"),
        ("We’re currently experiencing high demand, which may cause errors.", "rate_limited"),
        ("stream disconnected before completion: SECRET", "network"),
        ("Connection failed: error sending request for url", "network"),
        ("unexpected status 502 Bad Gateway: SECRET", "network"),
        ("The 'x' model is not supported when using Codex with a ChatGPT account.", "unknown"),
        ("SECRET something new", "network"),  # Then the notice before it is the best hint.
    ],
)
async def test_errors_from_events(
    program: PretendCodex, engine: CodexEngine, message: str, code: str
) -> None:
    notice = {"type": "error", "message": "Reconnecting... 2/5 (stream disconnected)"}
    program.set(notice, {"type": "turn.failed", "error": {"message": message}}, code=1)
    error = await fail(engine)
    assert error.code == code
    assert "SECRET" not in str(error)


@pytest.mark.parametrize(
    ("problem", "exit_code", "code"),
    [
        ("Error: Not logged in. Run `codex login` or set CODEX_API_KEY.", 1, "not_signed_in"),
        ("error: unexpected argument '--web-search' found", 2, "not_installed"),
        ("Error: Unknown feature flag: hooks", 1, "not_installed"),
        ("Error: Missing optional dependency @openai/codex-win32-x64.", 1, "not_installed"),
        ("env: node: No such file or directory", 127, "not_installed"),
        ("SECRET", 1, "unknown"),
        ("", 3, "unknown"),
    ],
)
async def test_errors_from_the_program(
    program: PretendCodex, engine: CodexEngine, problem: str, exit_code: int, code: str
) -> None:
    program.set(problem=problem, code=exit_code)
    error = await fail(engine)
    assert error.code == code
    assert "SECRET" not in str(error)


async def test_private_text_is_not_logged(
    program: PretendCodex, engine: CodexEngine, tmp_path: Path
) -> None:
    configure_logging(tmp_path, "test.log")
    program.set({"type": "error", "message": "SECRET"}, problem="SECRET", code=1)
    await fail(engine)
    [line] = (tmp_path / "test.log").read_text(encoding="utf-8").splitlines()
    assert line.endswith("codex_failed task=score_jobs code=unknown exit_code=1")


async def test_the_retry_time_is_passed_on(program: PretendCodex, engine: CodexEngine) -> None:
    message = "You’ve hit your usage limit. Try again at Mar 3rd, 2099 4:05 PM."
    program.set({"type": "turn.failed", "error": {"message": message}}, code=1)
    assert (await fail(engine)).retry_at == datetime(2099, 3, 3, 16, 6).astimezone()


@pytest.mark.parametrize(
    ("shown", "expected"),
    [
        ("3:05 PM", (2026, 12, 26, 15, 6)),
        ("Dec 31st, 2026 12:59 AM", (2026, 12, 31, 1, 0)),
        ("Jan 2nd, 2027 12:00 PM", (2027, 1, 2, 12, 1)),
        ("9:00 AM", None),  # Already over.
        ("Feb 31st, 2027 9:00 AM", None),
        ("a later time", None),
    ],
)
def test_retry_times_are_local(shown: str, expected: tuple[int, ...] | None) -> None:
    now = datetime(2026, 12, 26, 10, 30).astimezone()
    when = codex._retry_time(f"or try again at {shown}.", now.astimezone(UTC))
    if expected is None:
        assert when is None
    else:
        assert when == datetime(*expected).astimezone()  # type: ignore[arg-type]


# --- Stopping -----------------------------------------------------------------------------------


async def grows(path: Path, seconds: float = 0.2) -> bool:
    before = path.stat().st_size
    await asyncio.sleep(seconds)
    return path.stat().st_size > before


@pytest.mark.parametrize("reason", ["timeout", "cancelled"])
async def test_stopping_also_ends_the_programs_that_codex_started(
    program: PretendCodex, engine: CodexEngine, reason: str
) -> None:
    program.set(grandchild=True, seconds=60)
    alive = program.folder / "alive.txt"
    cancel = CancelToken()

    async def stop() -> None:
        while not alive.exists() or alive.stat().st_size == 0:
            await asyncio.sleep(0.02)
        assert await grows(alive)
        if reason == "cancelled":
            cancel.cancel()

    slow = 5 if sys.platform == "win32" else 1  # Programs start slowly there.
    limit = slow if reason == "timeout" else 30
    with pytest.raises(EngineError) as caught:
        await asyncio.gather(
            run_with_limits(engine, task(timeout_seconds=limit), cancel),
            asyncio.wait_for(stop(), 30),
        )
    assert caught.value.code == reason
    assert not await grows(alive)
    [call] = program.calls
    assert not Path(call["private"]).exists()


async def test_nothing_starts_after_cancelling(program: PretendCodex, engine: CodexEngine) -> None:
    with pytest.raises(EngineError, match="cancelled"):
        await engine.run(task(), CancelToken(lambda: True))
    assert not (program.folder / "calls.jsonl").exists()


# --- Finding and checking Codex -----------------------------------------------------------------


async def test_codex_is_not_installed(engine: CodexEngine) -> None:
    assert (await fail(engine)).code == "not_installed"
    health = await engine.check()
    assert (health.ready, health.code) == (False, "not_installed")


@pytest.mark.skipif(sys.platform == "win32", reason="These folders are for the Mac")
async def test_codex_is_found_when_the_mac_app_has_a_short_path(
    pretend: PretendCodex, engine: CodexEngine, shim: Path, tmp_path: Path
) -> None:
    versions = tmp_path / "home" / ".nvm" / "versions" / "node"
    for version in ("v9.11.2", "v22.3.0", "v20.19.0"):
        (versions / version / "bin").mkdir(parents=True)
        (versions / version / "bin" / "codex").symlink_to(shim)
    assert (await engine.check()).ready
    await engine.run(task(), CancelToken())
    newest = versions / "v22.3.0" / "bin"
    assert pretend.calls[0]["environment"]["PATH"].split(os.pathsep)[0] == str(newest)


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows uses codex.cmd")
async def test_windows_finds_a_program_that_was_just_installed(
    pretend: PretendCodex, engine: CodexEngine, shim: Path, tmp_path: Path
) -> None:
    npm = tmp_path / "home" / "AppData" / "Roaming" / "npm"
    npm.mkdir(parents=True)
    shutil.copy(shim, npm)
    assert (await engine.check()).ready


async def test_folder_names_that_a_cmd_file_cannot_take_are_refused(
    engine: CodexEngine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(codex, "_find_program", lambda: tmp_path / "A&B" / "codex.CMD")
    error = await fail(engine)
    assert "character" in error.detail


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ({"text": "Logged in using ChatGPT", "code": 0}, None),
        ({"text": "Logged in using access token", "code": 0}, None),
        ({"text": "Not logged in", "code": 1}, "not_signed_in"),
        ({"text": "API key configured - sk-SECRET", "code": 0}, "not_signed_in"),
        ({"text": "Error checking login status: SECRET", "code": 1}, "unknown"),
    ],
)
async def test_check_reports_the_sign_in(
    program: PretendCodex, engine: CodexEngine, status: dict[str, Any], code: str | None
) -> None:
    program.set(status=status)
    health = await engine.check()
    assert (health.ready, health.code) == (code is None, code)
    assert "SECRET" not in health.detail
    if health.ready:
        assert "0.180.0" in health.detail


async def test_a_check_that_hangs_is_stopped(
    program: PretendCodex, engine: CodexEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex, "CHECK_SECONDS", 0.3)
    program.set(status={"text": "", "code": 0, "seconds": 60})
    assert (await engine.check()).code == "timeout"

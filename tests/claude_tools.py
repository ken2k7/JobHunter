"""A pretend Claude Code. Tests never find or start the real one (see ``conftest.py``)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROGRAM = r"""
import html, json, os, re, subprocess, sys, time
from pathlib import Path

here, arguments = Path(sys.argv[1]), sys.argv[2:]
plan = json.loads((here / "plan.json").read_text("utf-8"))
signed_in = here / "signed-in"


def say(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def note(**call):
    call |= {"arguments": arguments, "folder": os.getcwd(), "environment": dict(os.environ)}
    with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(call) + "\n")


if arguments == ["auth", "status"]:
    time.sleep(plan["status_seconds"])
    if plan["status"] is not None:
        say(plan["status"])
        sys.exit(plan["code"])
    if signed_in.exists():
        kind = {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": plan["plan"]}
    else:
        kind = {"loggedIn": False, "authMethod": "none"}
    say(json.dumps(kind | {"apiProvider": "firstParty"}, indent=2))
    sys.exit(0 if signed_in.exists() else 1)
if arguments[:2] == ["auth", "login"]:
    note()
    if plan["login"] == "wait":
        time.sleep(60)
    if plan["login"] == "fail":
        sys.exit(1)
    signed_in.touch()
    sys.exit(0)
if arguments == ["update"]:
    note()
    (here / "updated").touch()
    sys.exit(0)

question = sys.stdin.buffer.read().decode("utf-8")
note(prompt=question)
if plan["grandchild"]:
    # It ends by itself after a while, in case a test fails to stop it.
    code = "import sys, time\nfor _ in range(2000):\n open(sys.argv[1], 'a').write('.')"
    code += "\n time.sleep(0.02)"
    subprocess.Popen([sys.executable, "-S", "-c", code, str(here / "alive.txt")])
time.sleep(plan["seconds"])
if plan["too_old"] and not (here / "updated").exists():
    sys.stderr.write("It looks like your version of Claude Code (1.0.0) needs an update.\n")
    sys.exit(1)
model = arguments[arguments.index("--model") + 1]
if plan["output"] is not None and plan["only_for"] in (None, model):
    for line in plan["output"]:
        say(line)
    sys.stderr.write(plan["problem"])
    sys.exit(plan["code"])
used = {"claude-sonnet": {"inputTokens": 100, "outputTokens": 7, "webSearchRequests": 2,
        "cacheReadInputTokens": 20, "cacheCreationInputTokens": 3}}
done = {"type": "result", "subtype": "success", "is_error": False, "modelUsage": used}
if "stream-json" in arguments:
    say(json.dumps({"type": "system", "subtype": "init"}))
    for piece in plan["pieces"]:
        delta = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": piece}}
        say(json.dumps({"type": "stream_event", "event": delta}))
        time.sleep(plan["between"])
    say(json.dumps(done | {"result": "".join(plan["pieces"])}))
else:
    fields = list(json.loads(arguments[arguments.index("--json-schema") + 1])["properties"])
    answer = plan["answer"]
    for field in fields:
        answer = plan["answers"].get(field, answer)
    if fields == ["ok"]:
        answer = {"ok": True}
    elif fields == ["checks"] and "checks" not in plan["answers"]:  # Every sentence is true.
        ids = re.findall(r'"sentence_id":\s*"([^"]+)"', html.unescape(question))
        checks = [{"sentence_id": i, "result": "supported", "explanation": ""} for i in ids]
        answer = {"checks": checks}
    say(json.dumps(done | {"result": "", "structured_output": answer}, ensure_ascii=False))
"""


class PretendClaude:
    """The plan and the calls of one test."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        self.folder = folder
        self.plan: dict[str, Any] = {
            "status": None,
            "status_seconds": 0,
            "plan": "pro",
            "login": "ok",
            "output": None,
            "only_for": None,  # The model that gives this output. The others answer.
            "problem": "",
            "code": 0,
            "answer": {"title": 'Zażółć "gęślą" jaźń'},
            "answers": {},  # For a question whose answer has this field.
            "pieces": ["Hello ", "there."],
            "between": 0,
            "seconds": 0,
            "grandchild": False,
            "too_old": False,
        }
        (folder / "pretend.py").write_text(PROGRAM, encoding="utf-8")
        self.set()

    @property
    def command(self) -> str:
        """For ``claude.INSTEAD``. The app and the worker then start this one."""
        return json.dumps([sys.executable, "-S", str(self.folder / "pretend.py"), str(self.folder)])

    def set(self, *events: dict[str, Any] | str, **changes: Any) -> None:
        if events:
            changes["output"] = [e if isinstance(e, str) else json.dumps(e) for e in events]
        self.plan |= changes
        # In one step, because the program can read it at the same moment.
        new = self.folder / "plan.new"
        new.write_text(json.dumps(self.plan), encoding="utf-8")
        new.replace(self.folder / "plan.json")

    def sign_in(self, on: bool = True) -> None:
        file = self.folder / "signed-in"
        file.touch() if on else file.unlink(missing_ok=True)

    @property
    def calls(self) -> list[dict[str, Any]]:
        file = self.folder / "calls.jsonl"
        lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        return [json.loads(line) for line in lines]

    @property
    def questions(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if "-p" in call["arguments"]]


def failure(text: str, status: int | None = None) -> dict[str, Any]:
    """How Claude Code reports a problem: as a "success" with ``is_error``."""
    return {
        "type": "result",
        "subtype": "success",
        "is_error": True,
        "api_error_status": status,
        "result": text,
    }

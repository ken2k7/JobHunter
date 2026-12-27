"""Dad connects his own Claude plan with one button. Claude Code is a pretend one."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.app import checks
from jobhelper.app.companion import Companion
from jobhelper.app.services import claude as account
from jobhelper.app.tour import fill_tour
from jobhelper.shared.engines import claude
from jobhelper.shared.logging import set_private_details
from jobhelper.shared.models import StatusFile, utc_now
from tests.claude_tools import PretendClaude, failure
from tests.integration.app_tools import AppUnderTest, running_app
from tests.integration.worker_tools import until

SIGN_IN = ["auth", "login", "--claudeai"]


class Clock:
    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self) -> Any:
        return self.now


class Laptop:
    """Dad's app on a laptop that also does the searching. The worker itself is not started."""

    def __init__(self, app: AppUnderTest, clock: Clock) -> None:
        self.app, self.clock = app, clock
        self.companion = Companion([], app.folders.data_root / "exchange", app.root / "worker")
        self.companion.exchange.mkdir(parents=True)
        self.claude = app.state.work_with(self.companion)

    @property
    def shown(self) -> tuple[str, str | None]:
        info = self.app.client.get("/api/session").json()["claude"]
        return info["state"], info["problem"]

    def press(self) -> None:
        assert self.app.client.post("/api/settings/claude").is_success

    def connect(self) -> tuple[str, str | None]:
        self.press()
        until(lambda: self.shown[0] in ("connected", "not_connected"), 30)
        return self.shown

    @property
    def told_worker(self) -> bool:
        return (self.app.root / "worker" / "claude-connected").exists()

    def wait_with(self, code: str | None) -> None:
        """A search that waits, with this reason from the worker."""
        exchange = self.app.state.connection.require()
        [request] = [path.stem for path in (exchange.root / "requests").glob("*.json")]
        status = StatusFile(
            request_id=request,
            state="accepted" if code else "running",
            message="",
            error_code=code,
            updated_at=self.clock.now,
        )
        folder = exchange.root / "status"
        folder.mkdir(exist_ok=True)
        (folder / f"{request}.json").write_text(status.model_dump_json(), encoding="utf-8")
        self.app.state.requests.poll()


@pytest.fixture
def laptop(tmp_path: Path) -> Iterator[Laptop]:
    clock = Clock()
    with running_app(tmp_path, clock=clock, own_exchange=tmp_path / "app" / "exchange") as app:
        fill_tour(app.state)
        laptop = Laptop(app, clock)
        yield laptop
        laptop.claude.close()
    set_private_details(None)


# --- The button ---------------------------------------------------------------------------------


def test_one_button_signs_in_tries_it_and_tells_the_worker(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    assert laptop.shown == ("checking", None)
    laptop.claude.look()
    assert laptop.shown == ("not_connected", None)
    assert not laptop.app.client.get("/api/session").json()["chat_ready"]
    assert laptop.connect() == ("connected", None)
    login, question = pretend_claude.calls
    assert login["arguments"] == SIGN_IN
    assert "-p" in question["arguments"], "one tiny question proves that it really works"
    assert laptop.told_worker
    assert laptop.app.client.get("/api/session").json()["chat_ready"]
    assert laptop.connect() == ("connected", None)
    assert [c["arguments"] for c in pretend_claude.calls].count(SIGN_IN) == 1, "once is enough"


def test_a_missing_program_is_installed_first(
    laptop: Laptop, pretend_claude: PretendClaude, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = Path(json.loads(pretend_claude.command)[2])
    hidden = script.with_name("later.py")
    here = json.loads(pretend_claude.command)
    monkeypatch.setenv(claude.INSTEAD, json.dumps([str(hidden)]))
    seen: list[str] = []

    async def install(self: claude.ClaudeCode) -> bool:
        seen.append(laptop.shown[0])
        monkeypatch.setenv(claude.INSTEAD, json.dumps(here))
        return True

    monkeypatch.setattr(claude.ClaudeCode, "install", install)
    laptop.claude.look()
    assert laptop.shown == ("not_connected", None)
    assert laptop.connect() == ("connected", None)
    assert seen == ["installing"]


def test_an_installation_that_fails(laptop: Laptop) -> None:
    assert laptop.connect() == ("not_connected", "install_failed")
    assert not laptop.told_worker


def test_a_sign_in_that_dad_does_not_finish(laptop: Laptop, pretend_claude: PretendClaude) -> None:
    pretend_claude.set(login="fail")
    assert laptop.connect() == ("not_connected", "sign_in_failed")
    pretend_claude.set(login="ok")
    laptop.claude.look()
    assert laptop.shown == ("not_connected", "sign_in_failed"), "the reason stays on the screen"
    pretend_claude.sign_in()  # In another window, for example.
    laptop.claude.look()
    assert laptop.shown == ("connected", None)


def test_the_page_can_be_opened_again(laptop: Laptop, pretend_claude: PretendClaude) -> None:
    pretend_claude.set(login="wait")
    laptop.press()
    until(lambda: laptop.shown[0] == "signing_in" and pretend_claude.calls)
    laptop.claude.look()
    assert laptop.shown[0] == "signing_in", "looking does not disturb it"
    pretend_claude.set(login="ok")
    assert laptop.connect() == ("connected", None)
    assert [c["arguments"] for c in pretend_claude.calls][:2] == [SIGN_IN, SIGN_IN]


def test_nobody_comes_back_from_the_sign_in_page(
    laptop: Laptop, pretend_claude: PretendClaude, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(account, "SIGN_IN_SECONDS", 0.5)
    pretend_claude.set(login="wait")
    assert laptop.connect() == ("not_connected", "sign_in_failed")


def test_closing_the_app_ends_an_open_sign_in(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.set(login="wait")
    laptop.press()
    until(lambda: pretend_claude.calls)
    laptop.claude.close()
    assert laptop.claude._thread is not None
    assert not laptop.claude._thread.is_alive()


# --- Accounts and answers that do not work --------------------------------------------------------


@pytest.mark.parametrize(
    ("plan", "text", "shown"),
    [
        (None, "SECRET", ("not_connected", "no_plan")),
        ("pro", "SECRET", ("not_connected", "other")),
        ("pro", "Your organization does not have access.", ("not_connected", "no_plan")),
        ("pro", "Your Claude session has expired.", ("not_connected", "not_signed_in")),
        ("pro", "Unable to connect to API", ("not_connected", "network")),
        ("pro", "You've hit your session limit · resets 3pm", ("connected", None)),
        ("pro", "Overloaded", ("connected", None)),
    ],
)
def test_what_the_first_question_can_find(
    laptop: Laptop,
    pretend_claude: PretendClaude,
    plan: str | None,
    text: str,
    shown: tuple[str, str | None],
) -> None:
    pretend_claude.set(failure(text), plan=plan, code=1)
    assert laptop.connect() == shown
    laptop.claude.look()
    if shown[1] != "network":  # That one can end by itself.
        assert laptop.shown == shown, "being signed in is not enough"
    pretend_claude.set(output=None, plan="pro", code=0)
    assert laptop.connect() == ("connected", None)


def test_an_old_sign_in_that_has_ended_is_renewed(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.sign_in()
    laptop.claude.look()
    assert laptop.shown == ("connected", None)
    pretend_claude.set(failure("Your Claude session has expired."), code=1)
    assert laptop.connect() == ("not_connected", "not_signed_in")
    assert SIGN_IN in [c["arguments"] for c in pretend_claude.calls]


def test_a_version_that_is_too_old_is_updated(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.sign_in()
    pretend_claude.set(too_old=True)
    assert laptop.connect() == ("connected", None)
    assert ["update"] in [c["arguments"] for c in pretend_claude.calls]


# --- Later --------------------------------------------------------------------------------------


def test_signing_out_is_noticed_and_updates_are_rare(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.sign_in()
    laptop.claude.look()
    pretend_claude.sign_in(False)
    laptop.claude.look()
    assert laptop.shown == ("connected", None), "it is not started twice a minute"
    laptop.clock.now += account.CHECK_AGAIN_AFTER
    laptop.claude.look()
    assert laptop.shown == ("not_connected", "not_signed_in")
    pretend_claude.sign_in()
    laptop.claude.look()
    assert laptop.shown == ("connected", None)
    assert pretend_claude.calls == []
    laptop.clock.now += account.UPDATE_AFTER
    laptop.claude.look()
    laptop.claude.look()
    assert [c["arguments"] for c in pretend_claude.calls] == [["update"]]


def test_a_search_that_waits_for_a_new_sign_in(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.sign_in()
    laptop.claude.look()
    assert laptop.app.client.post("/api/batches", json={}).is_success
    laptop.wait_with("usage_exhausted")
    assert laptop.shown == ("connected", None), "that goes on by itself"
    laptop.wait_with("not_signed_in")
    assert laptop.shown == ("not_connected", "not_signed_in")
    assert laptop.connect() == ("connected", None)
    assert SIGN_IN in [c["arguments"] for c in pretend_claude.calls], "the old one had ended"
    laptop.clock.now += timedelta(minutes=5)
    assert laptop.shown == ("not_connected", "not_signed_in"), "it did not help"
    laptop.wait_with(None)
    assert laptop.shown == ("connected", None)
    laptop.wait_with("blocked_by_admin")
    assert laptop.shown == ("not_connected", "no_plan")


def test_the_chat_uses_claude_and_notices_the_end_of_the_sign_in(
    laptop: Laptop, pretend_claude: PretendClaude
) -> None:
    pretend_claude.sign_in()
    laptop.claude.look()

    def ask() -> list[dict[str, Any]]:
        answer = laptop.app.client.post("/api/chats/1/messages", json={"text": "Is it far?"})
        lines = [line for line in answer.text.splitlines() if line.startswith("data:")]
        return [json.loads(line.removeprefix("data:")) for line in lines]

    assert ask()[-1]["kind"] == "done"
    saved = laptop.app.client.get("/api/chats/1").json()["messages"][-1]
    assert (saved["role"], saved["text"]) == ("assistant", "Hello there.")
    assert "Is it far?" in pretend_claude.questions[0]["prompt"]
    pretend_claude.set(failure("Not logged in · Please run /login"), code=1)
    assert ask()[-1]["code"] == "not_signed_in"
    assert laptop.shown == ("not_connected", "not_signed_in")
    laptop.claude.look()
    assert laptop.shown == ("not_connected", "not_signed_in"), "being signed in is not enough"
    refused = laptop.app.client.post("/api/chats/1/messages", json={"text": "x"})
    assert refused.json()["error"]["code"] == "chat_not_connected"


def test_without_a_worker_there_is_no_claude(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        assert app.client.get("/api/session").json()["claude"] is None
        assert app.client.post("/api/settings/claude").status_code == 409


def test_doctor_looks_at_claude(laptop: Laptop, pretend_claude: PretendClaude) -> None:
    found = checks._check_claude(laptop.app.state)
    assert (found.state, "Connect Claude" in found.text) == ("note", True)
    pretend_claude.sign_in()
    assert checks._check_claude(laptop.app.state).state == "ok"

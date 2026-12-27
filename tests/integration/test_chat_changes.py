"""Changing resumes and letters from a chat (SPEC.md Sections 14.7 and 18.4)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from docx import Document
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.app.chat.wishes import WishFinder
from jobhelper.app.services import changing, files
from jobhelper.app.services.chat import NewMessage
from jobhelper.app.tour import fill_tour
from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineError, EngineHealth
from jobhelper.shared.engines.mock import MockChatEngine, MockEngine, read_tag
from jobhelper.shared.logging import set_private_details
from tests.integration.app_tools import AppUnderTest, running_app
from tests.integration.test_chat import ask, messages, refused, use, whole

WISH = "Please add that I repaired 9 forklifts"
NAMES = "- Sam Rivera - Example Logistics"


class Writer:
    """The pretend AI, which also remembers what it was asked. ``before`` can do more."""

    name = "test"

    def __init__(self, before: Callable[[AITask], None] = lambda _: None) -> None:
        self.engine = MockEngine()
        self.before = before
        self.tasks: list[AITask] = []

    async def check(self) -> EngineHealth:
        return EngineHealth(ready=True)

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        self.tasks.append(task)
        self.before(task)
        return await self.engine.run(task, cancel)


@pytest.fixture
def app() -> Iterator[AppUnderTest]:
    with (
        TemporaryDirectory(prefix="jh") as folder,
        running_app(
            Path(folder), sample_data=True, _sample_chat=MockChatEngine(delay_seconds=0)
        ) as made,
    ):
        fill_tour(made.state)
        with made.state.db.writing() as connection:  # Three jobs are enough here.
            connection.execute("DELETE FROM jobs WHERE id > 3")
        made.state.files.make_waiting()
        yield made
    set_private_details(None)


def writer(app: AppUnderTest, before: Callable[[AITask], None] = lambda _: None) -> Writer:
    app.state._sample_writer = made = Writer(before)
    return made


def details(app: AppUnderTest, job_id: int = 1) -> dict[str, Any]:
    job: dict[str, Any] = app.client.get(f"/api/jobs/{job_id}").json()
    return job


def words(path: str) -> str:
    return "\n".join(p.text for p in Document(path).paragraphs)


def undo(app: AppUnderTest, message: int, chat: int = 1, **only: Any) -> Any:
    return app.client.post(f"/api/chats/{chat}/messages/{message}/undo", json=only)


def again(app: AppUnderTest, message: int, chat: int = 1) -> list[str]:
    answer = app.client.post(f"/api/chats/{chat}/messages/{message}/again")
    assert answer.status_code == 200, answer.text
    lines = [line for line in answer.text.splitlines() if line.startswith("data:")]
    return [json.loads(line.removeprefix("data:"))["kind"] for line in lines]


# --- One job ---


def test_a_wish_in_the_chat_changes_the_word_file(app: AppUnderTest) -> None:
    old = details(app)["resume_path"]
    pieces = ask(app, WISH)
    assert [piece["kind"] for piece in pieces[-2:]] == ["changing", "done"]
    assert "change_resume" not in "".join(piece["text"] for piece in pieces)
    answer = messages(app)[-1]
    assert answer["text"] == "I will change that in your resume."
    [change] = answer["changes"]
    assert (change["state"], change["kind"], change["version"]) == ("done", "resume", 2)
    assert change["file_name"] == f"Resume {NAMES} v2.docx"
    assert "wish" not in change
    [made] = change["changes"]
    assert (made["kind"], made["before"]) == ("added", [])
    assert made["after"][0].rstrip(".") == "Repaired 9 forklifts"
    assert made["why"] == "You asked to add this."
    new = details(app)["resume_path"]
    assert new != old
    assert "Repaired 9 forklifts" in words(new)
    assert "Repaired 9 forklifts" not in words(old)
    # Everything else is there, and the list of the job says the same.
    assert set(words(old).split("\n")) <= set(words(new).split("\n"))
    assert "Repaired 9 forklifts" in json.dumps(details(app)["resume_changes"])


def test_every_change_can_be_taken_back_one_after_the_other(app: AppUnderTest) -> None:
    before = words(details(app)["resume_path"])
    ask(app, WISH)
    ask(app, "Please add that I taught 7 drivers")
    first, second = (message for message in messages(app) if message["changes"])
    assert [m["changes"][0]["can_undo"] for m in (first, second)] == [False, True]
    assert undo(app, first["id"]).json()["error"]["code"] == "changed"
    assert undo(app, second["id"]).status_code == 200
    now = words(details(app)["resume_path"])
    assert "Repaired 9" in now
    assert "Taught 7" not in now
    first, second = (message for message in messages(app) if message["changes"])
    assert second["changes"][0]["undone"]
    assert first["changes"][0]["can_undo"]
    assert undo(app, first["id"]).status_code == 200
    assert words(details(app)["resume_path"]) == before
    engine = use(app, "Yes.")
    ask(app, "What did you do?")
    assert whole(engine.requests[0]).count("he took this change back") == 2


def test_the_chat_knows_the_exact_files_and_what_it_did(app: AppUnderTest) -> None:
    ask(app, WISH)
    path = details(app)["resume_path"]
    document = Document(path)
    document.add_paragraph("A line that I typed in Word")
    document.save(path)
    engine = use(app, "Yes.")
    ask(app, "What is in my resume now?")
    known = engine.requests[0].turns[0].text
    resume = read_tag(known, "resume")
    assert "Repaired 9 forklifts" in resume
    assert "A line that I typed in Word" in resume
    assert "Sam Rivera" not in known
    assert "[NAME]" in resume
    own = read_tag(known, "own_resume")
    assert "Repaired 9" not in own
    assert "Supervised a team of 18 across two shifts" in own
    letter = read_tag(known, "cover_letter")
    assert "Dear Hiring Manager," in letter
    assert "Yours sincerely," in letter
    assert "Repaired 9 forklifts" in read_tag(known, "changes")
    assert read_tag(known, "company")
    assert details(app)["posting_text"][:200] in known
    said = engine.requests[0].turns[1:-1]
    assert said[0].text == WISH
    assert "was changed:\n- Added a line" in said[1].text
    assert "<change_resume>" not in said[1].text


def test_what_dad_changed_in_word_goes_into_the_next_file(app: AppUnderTest) -> None:
    """The pretend AI adds only one thing, so this looks at what the real one is asked."""
    path = details(app)["resume_path"]
    document = Document(path)
    line = next(p for p in document.paragraphs if "18" in p.text and "shifts" in p.text)
    old = line.text
    line.runs[0].text = "Supervised a team of 18 people across two shifts, day and night"
    for run in line.runs[1:]:
        run.text = ""
    document.add_paragraph("Call me on +974 5555 0100")
    document.save(path)
    asked = writer(app)
    ask(app, WISH)
    wish = read_tag(asked.tasks[0].prompt, "wish")
    assert f'He changed "{old}" to "Supervised a team of 18 people across two shifts' in wish
    assert "5555" not in wish
    [change] = messages(app)[-1]["changes"]
    assert change["was_edited"], json.dumps(change)
    assert "day and night" in words(path)  # His own file is still there.


def test_nothing_goes_unless_dad_asks_for_it_himself(app: AppUnderTest) -> None:
    line = "Supervised a team of 18 across two shifts"
    use(app, f"I will make it shorter. <change_resume>Remove {line}</change_resume>")
    ask(app, "Can you make my resume shorter?")
    [change] = messages(app)[-1]["changes"]
    assert change["state"] == "nothing"
    assert "you didn't ask to remove it" in change["not_done"][0]
    assert details(app)["resume_path"].endswith(f"Resume {NAMES}.docx")
    ask(app, f"Remove {line}")
    [change] = messages(app)[-1]["changes"]
    assert [found["kind"] for found in change["changes"]] == ["left_out"]
    assert line not in words(details(app)["resume_path"])
    assert details(app)["has_left_out_lines"]


def test_the_letter_can_be_changed_and_written_in_the_same_chat(app: AppUnderTest) -> None:
    ask(app, "Please say in the letter: add that I can start in January")
    [change] = messages(app)[-1]["changes"]
    assert (change["kind"], change["state"], change["version"]) == ("cover_letter", "done", 2)
    assert "I can start in January" in details(app)["cover_letter"]
    assert undo(app, messages(app)[-1]["id"]).status_code == 200
    assert "January" not in details(app)["cover_letter"]

    with app.state.db.writing() as connection:  # A job from before there were letters.
        connection.execute("UPDATE jobs SET letter_json = NULL WHERE id = 2")
        connection.execute("DELETE FROM document_versions WHERE kind = 'cover_letter'")
        connection.execute("DELETE FROM files WHERE kind = 'cover_letter'")
    assert app.client.get("/api/chats/2").json()["has_letter"] is False
    asked = writer(app)
    ask(app, "Write a cover letter for this job.", job=2)
    [change] = messages(app, 2)[-1]["changes"]
    assert (change["state"], change["is_new"], change["can_undo"]) == ("done", True, False)
    assert asked.tasks[0].name == "write_letter"
    assert "change_letter" not in {task.name for task in asked.tasks}
    assert app.client.get("/api/chats/2").json()["has_letter"] is True
    assert "Sam Rivera" in words(details(app, 2)["cover_letter_path"])


def test_both_files_can_change_after_one_answer(app: AppUnderTest) -> None:
    use(
        app,
        "I will do both.\n<change_resume>add that I repaired 9 forklifts</change_resume>\n",
        "<change_letter>add that I can start in January</change_letter>",
    )
    ask(app, "Say that I repaired 9 forklifts, and in the letter that I can start in January")
    changes = messages(app)[-1]["changes"]
    assert [(change["kind"], change["state"]) for change in changes] == [
        ("resume", "done"),
        ("cover_letter", "done"),
    ]
    assert undo(app, messages(app)[-1]["id"], kind="cover_letter").status_code == 200
    changes = messages(app)[-1]["changes"]
    assert [change["undone"] for change in changes] == [False, True]


def test_no_contact_details_go_to_the_ai(app: AppUnderTest) -> None:
    contact = app.state.contacts.require()
    asked = writer(app)
    ask(app, f"Hello, I am {contact.full_name}, {contact.phone}.", is_checked=True)
    ask(app, f"{WISH}. Mail me at {contact.email}")
    ask(app, "In the letter, add that I can start in January")
    assert len(asked.tasks) >= 4
    for task in asked.tasks:
        for secret in (contact.full_name, contact.email, contact.phone):
            assert secret
            assert secret not in task.prompt
    assert "[NAME]" in asked.tasks[0].prompt


def test_words_without_a_place_in_his_file_are_named(app: AppUnderTest) -> None:
    """Dad's own file can be without a headline, for example. Then no new file is made."""

    def nowhere(*_: Any, **__: Any) -> Any:
        raise files.DoesNotFit(["Leader of teams"])

    app.state.files.change_resume = nowhere  # type: ignore[method-assign]
    ask(app, WISH)
    [change] = messages(app)[-1]["changes"]
    assert change["state"] == "nothing"
    assert "“Leader of teams”" in change["not_done"][0]
    assert details(app)["resume_path"].endswith(f"Resume {NAMES}.docx")


# --- When something goes wrong ---


@pytest.mark.parametrize("code", ["usage_exhausted", "network"])
def test_a_failed_change_can_be_tried_again(app: AppUnderTest, code: Any) -> None:
    def fail(_: AITask) -> None:
        raise EngineError(code)

    writer(app, fail)
    assert ask(app, WISH)[-1]["kind"] == "done"
    answer = messages(app)[-1]
    assert [(c["state"], c["problem"]) for c in answer["changes"]] == [("failed", code)]
    assert answer["text"]
    assert details(app)["resume_path"].endswith(f"Resume {NAMES}.docx")

    writer(app)
    assert again(app, answer["id"]) == ["changing", "done"]
    [change] = messages(app)[-1]["changes"]
    assert (change["state"], change["problem"]) == ("done", None)
    assert "Repaired 9" in words(details(app)["resume_path"])


def test_a_short_wait_helps_when_the_ai_is_busy(app: AppUnderTest) -> None:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    def busy(_: AITask) -> None:
        if len(waited) < 2:
            raise EngineError("rate_limited")

    app.state.changing._sleep = sleep
    writer(app, busy)
    ask(app, WISH)
    assert waited == list(changing.WAITS)
    assert messages(app)[-1]["changes"][0]["state"] == "done"


def test_the_chat_waits_for_files_that_are_still_being_made(app: AppUnderTest) -> None:
    """For example in the first seconds after an update, when Job Helper reads the older jobs."""
    real, tries = app.state.files.ready_job, []

    def ready(job_id: int) -> Any:
        tries.append(job_id)
        if len(tries) <= 3:
            raise files.ApiError("files_not_ready", "Not yet.", status=409, retryable=True)
        return real(job_id)

    async def sleep(seconds: float) -> None:
        assert seconds in changing.FILE_WAITS

    app.state.changing._sleep = sleep
    app.state.files.ready_job = ready  # type: ignore[method-assign]
    ask(app, WISH)
    assert messages(app)[-1]["changes"][0]["state"] == "done"

    def never(_: int) -> Any:
        raise files.ApiError("files_not_ready", "Not yet.", status=409, retryable=True)

    app.state.files.ready_job = never  # type: ignore[method-assign]
    ask(app, WISH)
    [change] = messages(app)[-1]["changes"]
    assert (change["state"], change["problem"]) == ("failed", "not_ready")


def test_only_an_answer_of_this_chat_can_be_tried_again(app: AppUnderTest) -> None:
    ask(app, WISH)
    for path in ("/api/chats/2/messages/2", "/api/chats/1/messages/99"):
        assert app.client.post(f"{path}/again").json()["error"]["code"] == "not_found"
        assert app.client.post(f"{path}/undo", json={}).json()["error"]["code"] == "not_found"
    assert again(app, messages(app)[-1]["id"]) == ["changing", "done"]  # Nothing is left to do.
    assert messages(app)[-1]["changes"][0]["version"] == 2


async def test_closing_the_window_does_not_stop_a_change(app: AppUnderTest) -> None:
    question = app.state.chats.ask(1, NewMessage(text=WISH))
    pieces = app.state.chats.answer(question)
    while (await anext(pieces)).kind != "changing":
        pass
    await pieces.aclose()
    app.state.chats.release(question)
    assert app.state.chats.read(1).is_answering
    await asyncio.gather(*app.state.chats._tasks.values())
    chat = app.state.chats.read(1)
    assert not chat.is_answering
    assert chat.messages[-1].changes[0].state == "done"


def test_after_a_restart_a_half_done_change_can_be_tried_again(app: AppUnderTest) -> None:
    ask(app, WISH)
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE chat_messages SET details_json = replace(details_json, "
            '\'"state":"done"\', \'"state":"working"\')'
        )
    [change] = messages(app)[-1]["changes"]
    assert (change["state"], change["problem"], change["can_undo"]) == (
        "failed",
        "cancelled",
        False,
    )


def test_a_change_that_was_made_in_between_is_not_lost(app: AppUnderTest) -> None:
    def other(task: AITask) -> None:
        if task.name == "change_resume":
            app.state.files.put_everything_back(1)

    writer(app, other)
    ask(app, WISH)
    [change] = messages(app)[-1]["changes"]
    assert (change["state"], change["problem"]) == ("failed", "changed")


# --- Several resumes ---


def test_one_wish_changes_every_chosen_resume(app: AppUnderTest) -> None:
    pieces = ask(app, WISH, job=0, jobs=[1, 3])
    assert pieces[-1]["kind"] == "done"
    question, answer = messages(app, 0)
    assert [job["job_id"] for job in question["jobs"]] == [1, 3]
    assert [(c["job_id"], c["state"]) for c in answer["changes"]] == [(1, "done"), (3, "done")]
    for job, is_changed in ((1, True), (2, False), (3, True)):
        path = details(app, job)["resume_path"]
        assert ("Repaired 9 forklifts" in words(path)) is is_changed
        assert (path.endswith(" v2.docx")) is is_changed
    # One of them, and then the rest.
    assert undo(app, answer["id"], 0, job_id=3).status_code == 200
    changes = messages(app, 0)[-1]["changes"]
    assert [change["undone"] for change in changes] == [False, True]
    assert undo(app, answer["id"], 0).status_code == 200
    assert undo(app, answer["id"], 0).status_code == 409
    for job in (1, 3):
        assert "Repaired 9" not in words(details(app, job)["resume_path"])


def test_the_shared_chat_knows_the_chosen_resumes(app: AppUnderTest) -> None:
    engine = use(app, "Which line do you mean?")
    ask(app, "Change that line", job=0, jobs=[1, 2])
    ask(app, "The first one", job=0, jobs=[2])
    first, second = engine.requests
    assert "several of his resumes" in first.system
    resumes = read_tag(first.turns[0].text, "resumes")
    assert "Example Logistics" in resumes
    assert "Sample Stores" in resumes
    assert "Example Logistics" not in read_tag(second.turns[0].text, "resumes")
    assert "(For these resumes: Operations Supervisor at Example Logistics" in second.turns[1].text
    assert messages(app, 1) == []
    assert messages(app, 0)[-1]["changes"] == []


def test_the_limit_of_the_plan_stops_the_rest_and_another_try_goes_on(app: AppUnderTest) -> None:
    def limit(task: AITask) -> None:
        if task.name == "change_resume" and len(asked.tasks) > 2:
            raise EngineError("usage_exhausted")

    asked = writer(app, limit)
    ask(app, WISH, job=0, jobs=[1, 2, 3])
    answer = messages(app, 0)[-1]
    assert [c["state"] for c in answer["changes"]] == ["done", "failed", "failed"]
    assert {c["problem"] for c in answer["changes"][1:]} == {"usage_exhausted"}
    writer(app)
    assert again(app, answer["id"], chat=0) == ["changing", "done"]
    changes = messages(app, 0)[-1]["changes"]
    assert [(c["state"], c["version"]) for c in changes] == [("done", 2)] * 3


def test_the_shared_chat_needs_resumes_and_can_be_cleared(app: AppUnderTest) -> None:
    assert refused(app, WISH, job=0)["code"] == "no_jobs"
    assert refused(app, WISH, job=0, jobs=[1, 99])["code"] == "not_found"
    assert refused(app, WISH, job=0, jobs=list(range(1, 23)))["code"] == "invalid_input"
    assert messages(app, 0) == []
    ask(app, "What is notice period?", job=0, jobs=[1])
    ask(app, "What is notice period?", job=1)
    assert app.client.delete("/api/chats/0").json()["messages"] == []
    assert len(messages(app, 1)) == 2


# --- The marks in an answer ---

PARTS = ["<", "change_", "<change_resume>", "</change_resume>", "<change_letter>", "Do it", " "]
PARTS += ["</change_letter>", "</", "resume>", "a < b", "\n"]


def read_whole(text: str) -> tuple[str, dict[Any, str]]:
    finder = WishFinder()
    shown = finder.add(text) + finder.end()
    return shown, finder.wishes


@given(st.lists(st.sampled_from(PARTS), max_size=14), st.integers(1, 7))
def test_marks_are_found_in_any_pieces(parts: list[str], size: int) -> None:
    text = "".join(parts)
    finder = WishFinder()
    pieces = [text[n : n + size] for n in range(0, len(text), size)]
    shown = "".join([*map(finder.add, pieces), finder.end()])
    assert (shown, finder.wishes) == read_whole(text)
    assert "<change_resume>" not in shown


def test_an_answer_that_ends_early_still_counts() -> None:
    assert read_whole("Yes. <change_resume>Add a line") == ("Yes. ", {"resume": "Add a line"})
    assert read_whole("Yes. <change_resume>Add a line</change_res") == (
        "Yes. ",
        {"resume": "Add a line"},
    )
    assert read_whole("a <change_letter> </change_letter>b") == ("a b", {})

"""Changes the resume or the letter of one job as Dad asks for it (SPEC.md Sections 14.7 and 18.4).

The AI proposes, and the same checks as for a new resume decide. Nothing leaves a resume unless
Dad asked for that in his own words. Every change is a new version with a file of its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from pydantic import BaseModel

from jobhelper.app.chat.checks import hide_contact_details
from jobhelper.app.documents.changes import ResumeChange
from jobhelper.app.errors import ApiError
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.documents import Documents
from jobhelper.app.services.files import DoesNotFit, Files, NewVersion
from jobhelper.app.services.preferences import PreferenceStore
from jobhelper.app.services.records import JobRecord
from jobhelper.app.services.versions import DocumentKind, MadeBy, ResumeState
from jobhelper.shared.answers import ChangeResumeAnswer
from jobhelper.shared.edits import Sheet, plain, with_reasons
from jobhelper.shared.engines.base import (
    AIEngine,
    AITask,
    CancelToken,
    EngineError,
    EngineErrorCode,
    run_validated,
)
from jobhelper.shared.engines.prompts import render
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import ContactDetails
from jobhelper.shared.privacy import PrivacyError, assert_safe_to_send
from jobhelper.shared.schemas import strict_schema
from jobhelper.shared.truth import missing_facts, with_additions
from jobhelper.shared.writing import Ask, change_resume

ChangeState = Literal["waiting", "working", "done", "nothing", "failed"]
ChangeProblem = EngineErrorCode | Literal["changed", "not_saved", "not_ready", "gone"]
QUESTION_SECONDS = 300.0
#: Waiting times after "too many questions at once".
WAITS = (10.0, 30.0)
#: Just after a search or an update, the files of a job can still be on their way.
FILE_WAITS = (2.0,) * 30
JUST_WRITE = "write a cover letter"  # The order for a first letter without special wishes.
MOST_EDITS = 20
REFUSED = (
    "Some new words said more than your profile and what you wrote here, so I left them out. "
    "If they are true, tell me the facts."
)
NO_LETTER = "I could not write a letter with only true sentences. Tell me what it should say."

# These parts can have a number or an address of the employer.
_EMPLOYERS_WORDS = ("posting", "company_notes", "cited_facts.JOB")
_PROBLEMS: dict[str, ChangeProblem] = {
    "changed": "changed",
    "not_saved": "not_saved",
    "files_not_ready": "not_ready",
    "not_found": "gone",
}


@dataclass(frozen=True)
class Wish:
    text: str  # What to do, in the words of the AI that talked with Dad.
    said: list[str]  # Everything that Dad wrote in this chat, word for word.
    conversation: str


@dataclass(frozen=True)
class Outcome:
    state: ChangeState
    version: int | None = None
    changes: list[ResumeChange] = field(default_factory=list)
    file_name: str = ""
    was_edited: bool = False
    put_back: bool = False
    is_new: bool = False  # The first letter of this job.
    not_done: list[str] = field(default_factory=list)
    problem: ChangeProblem | None = None


def _done(made: NewVersion, not_done: list[str], *, is_new: bool = False) -> Outcome:
    return Outcome(
        state="done",
        version=made.number,
        changes=made.changes,
        file_name=made.file_name,
        was_edited=made.was_edited,
        put_back=made.put_back,
        is_new=is_new,
        not_done=not_done,
    )


class Changing:
    def __init__(
        self,
        contacts: Contacts,
        preferences: PreferenceStore,
        files: Files,
        documents: Documents,
        engine: Callable[[], AIEngine | None],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._contacts = contacts
        self._preferences = preferences
        self._files = files
        self._documents = documents
        self._engine = engine
        self._sleep = sleep

    async def change(
        self, job_id: int, kind: DocumentKind, wish: Wish, made_by: MadeBy, cancel: CancelToken
    ) -> Outcome:
        """Never raises for something that Dad can read about in the chat."""
        engine = self._engine()
        if engine is None:
            return Outcome("failed", problem="not_signed_in")
        try:
            cancel.raise_if_cancelled()
            job = await self._ready_job(job_id, cancel)
            wish = await asyncio.to_thread(self._with_own_edits, job, kind, wish)
            ask = self._asker(engine, cancel)
            change = self._resume if kind == "resume" else self._letter
            outcome = await change(ask, job, wish, made_by)
        except EngineError as error:
            outcome = Outcome("failed", problem=error.code)
        except ApiError as error:
            outcome = Outcome("failed", problem=_PROBLEMS.get(error.detail.code, "unknown"))
        except PrivacyError as error:  # The message names the field and never the value.
            log_event("change_not_sent", error=error)
            outcome = Outcome("failed", problem="unknown")
        except Exception as error:
            log_event("change_failed", job_id=job_id, error=error)
            outcome = Outcome("failed", problem="unknown")
        log_event("document_changed", kind=kind, state=outcome.state, code=outcome.problem)
        return outcome

    async def _ready_job(self, job_id: int, cancel: CancelToken) -> JobRecord:
        for wait in FILE_WAITS:
            try:
                return await asyncio.to_thread(self._files.ready_job, job_id)
            except ApiError as error:
                if error.detail.code != "files_not_ready":
                    raise
            await self._sleep(wait)
            cancel.raise_if_cancelled()
        return await asyncio.to_thread(self._files.ready_job, job_id)

    # --- Asking the AI --------------------------------------------------------------------

    def _asker(self, engine: AIEngine, cancel: CancelToken) -> Ask:
        contact = self._contacts.read()

        async def ask[ModelT: BaseModel](
            task: str, model: type[ModelT], **data: Any
        ) -> ModelT | None:
            assert_safe_to_send(data, contact, employer_fields=_EMPLOYERS_WORDS)
            question = AITask(
                name=task,
                prompt=render(task, **data),
                output_schema=strict_schema(model),
                timeout_seconds=QUESTION_SECONDS,
            )
            for wait in (*WAITS, None):
                try:
                    return await run_validated(engine, question, model, cancel)
                except EngineError as error:
                    if error.code != "rate_limited" or wait is None:
                        raise
                await self._sleep(wait)
            raise AssertionError("unreachable")

        return ask

    def _with_own_edits(self, job: JobRecord, kind: DocumentKind, wish: Wish) -> Wish:
        """Dad may have changed the file in Word. His own words go into the next file, too."""
        contact = self._contacts.read()
        orders, said = [], []
        for edit in self._files.own_edits(job, kind)[:MOST_EDITS]:
            before, after = " ".join(edit.before), " ".join(edit.after)
            if any(_is_private(text, contact) for text in (before, after)):
                continue
            if before and after:
                orders.append(f'- He changed "{before}" to "{after}".')
            elif after:
                orders.append(f'- He added "{after}" ({edit.what}).')
            else:
                orders.append(f'- He took out "{before}".')
            said.append(after or f"Remove this line: {before}")
        if not orders:
            return wish
        text = "\n".join(
            [
                wish.text,
                "",
                "He has also changed the Word file himself. Make these changes as well, with his "
                "exact words:",
                *orders,
            ]
        )
        return replace(wish, text=text, said=[*wish.said, *said])

    # --- The resume -----------------------------------------------------------------------

    async def _resume(self, ask: Ask, job: JobRecord, wish: Wish, made_by: MadeBy) -> Outcome:
        before = await asyncio.to_thread(self._files.complete_state, job)
        known = with_additions(job.profile, before.additions)
        answer = await ask(
            "change_resume",
            ChangeResumeAnswer,
            profile=known,
            resume=Sheet(before.resume, known).shown(),
            posting=job.description_text,
            conversation=wish.conversation,
            wish=wish.text,
        )
        if answer is None:
            return Outcome("failed", problem="invalid_output")
        new = await change_resume(
            ask,
            job.profile,
            before.resume,
            before.additions,
            answer,
            wish.said,
            job.description_text,
            self._contacts.read(),
        )
        not_done = [*new.not_done, *([REFUSED] if new.refused else [])]
        if new.resume == before.resume:
            return Outcome("nothing", not_done=not_done)
        used = {
            source
            for lines in Sheet(
                new.resume, with_additions(job.profile, new.additions)
            ).lines.values()
            for source in lines.source_ids
        } | set(new.resume.skill_ids)
        additions = [item for item in new.additions if item.id in used]
        state = ResumeState(
            resume=new.resume,
            reasons=with_reasons(before.reasons, new.reasons),
            additions=additions,
            left_out=missing_facts(new.resume, job.profile),
        )
        try:
            made = await asyncio.to_thread(
                self._files.change_resume, job.id, state, made_by, _number(job, "resume")
            )
        except DoesNotFit as problem:
            return Outcome("nothing", not_done=[*not_done, *map(_no_place, problem.words)])
        return _done(made, [*not_done, *map(_no_place, made.unused)])

    # --- The cover letter -----------------------------------------------------------------

    async def _letter(self, ask: Ask, job: JobRecord, wish: Wish, made_by: MadeBy) -> Outcome:
        now = self._preferences.read()
        work = (now.work_authorization if now else "") or job.work_authorization
        rules = self._documents.rules(job, work, wish.said)
        about = job.notes.company
        letter, not_done, refused = job.letter, "", ""
        is_new = letter is None
        if letter is None:
            letter = await rules.write(ask, job.state.resume, about)
            if letter is None:
                return Outcome("nothing", not_done=[NO_LETTER])
        if not is_new or plain(wish.text).strip(" .") != JUST_WRITE:
            new, not_done = await rules.change(
                ask, job.state.resume, about, letter, wish.conversation, wish.text
            )
            refused = "" if new else REFUSED
            letter = new or letter
        problems = [text for text in (not_done, refused) if text]
        if letter == job.letter:
            return Outcome("nothing", not_done=problems)
        made = await asyncio.to_thread(
            self._files.change_letter, job.id, letter, made_by, _number(job, "cover_letter")
        )
        return _done(made, problems, is_new=is_new)


def _no_place(words: str) -> str:
    return (
        f"These words have no place in your own resume file, so I left them out: “{words}” "
        "You can add them in Word yourself."
    )


def _number(job: JobRecord, kind: DocumentKind) -> int | None:
    version = job.resume_version if kind == "resume" else job.letter_version
    return version.number if version else None


def _is_private(text: str, contact: ContactDetails | None) -> bool:
    return hide_contact_details(text, contact) != text

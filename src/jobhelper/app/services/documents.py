"""Makes the Word files of a job, and says what is different in them (SPEC.md Section 14).

Nothing is saved here. ``Files`` decides where a file goes and what is remembered about it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from jobhelper.app.documents.changes import ResumeChange, resume_changes
from jobhelper.app.documents.letter import LetterFacts, Look, look_of, make_letter
from jobhelper.app.documents.own_layout import LayoutError, OwnLayout
from jobhelper.app.documents.resume import make_resume
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.layout import Layouts
from jobhelper.app.services.records import JobRecord
from jobhelper.app.services.resume_text import extract_text
from jobhelper.app.services.versions import ResumeState
from jobhelper.shared.letters import Letters
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import ContactDetails, CoverLetter
from jobhelper.shared.truth import base_resume, lines_of, recheck_resume, with_additions

OTHER_LOOK = ResumeChange(
    kind="look",
    what="This resume has the look of Job Helper, not of your own file",
    before=[],
    after=[],
    why="My profile says why.",
)


@dataclass(frozen=True)
class MadeResume:
    data: bytes
    state: ResumeState  # As it stands in the file.
    changes: list[ResumeChange]  # Compared with Dad's own resume.
    warnings: list[str] = field(default_factory=list)
    is_own_look: bool = True


@dataclass(frozen=True)
class Step:
    """What one change does to the file from before."""

    changes: list[ResumeChange]
    unused: list[str]  # New words that have no place in Dad's own file.


@dataclass(frozen=True)
class _Written:
    data: bytes
    original: bytes  # Dad's own resume in the same look.
    state: ResumeState
    is_own_look: bool


class Documents:
    def __init__(self, contacts: Contacts, layouts: Layouts, clock: Callable[[], datetime]) -> None:
        self._contacts = contacts
        self._layouts = layouts
        self._clock = clock
        self._own_resume: tuple[str, bytes] | None = None

    # --- Resumes --------------------------------------------------------------------------

    def checked(self, job: JobRecord, state: ResumeState) -> tuple[ResumeState, bool]:
        """The truth checks run here again before anything is written (Section 14.2).

        This also brings back whatever is missing, unless Dad himself wanted it out. The second
        part of the answer says whether a line said too much.
        """
        known = with_additions(job.profile, state.additions)
        left_out = [*state.left_out, *(addition.id for addition in state.additions)]
        resume, problems = recheck_resume(state.resume, known, self._contacts.require(), left_out)
        if resume == state.resume:
            return state, False
        checks = {problem.check for problem in problems}
        log_event("resume_corrected_here", job_id=job.id, checks="+".join(sorted(checks)))
        return replace(state, resume=resume), bool(checks - {"complete", "history"})

    def resume(self, job: JobRecord, state: ResumeState) -> MadeResume:
        checked, said_too_much = self.checked(job, state)
        warnings = []
        if said_too_much:
            warnings.append(
                f"This laptop checked the resume for {job.company} again and put your own "
                "words back where the new ones said too much."
            )
        written, problem = self._write(job, checked)
        if problem:
            warnings.append(problem)
        changes = self._changes(job, written)
        return MadeResume(written.data, written.state, changes, warnings, written.is_own_look)

    def _changes(self, job: JobRecord, written: _Written) -> list[ResumeChange]:
        state = written.state
        known = with_additions(job.profile, state.additions)
        changes = resume_changes(written.original, written.data, known, state.resume, state.reasons)
        has_own_file = self._layouts.has_word_file()
        return changes if written.is_own_look or not has_own_file else [OTHER_LOOK, *changes]

    def step(
        self, job: JobRecord, before: ResumeState, wanted: ResumeState, after: MadeResume
    ) -> Step:
        """What one change in a chat did to the file. No change at all if the look would go."""
        old, _ = self._write(job, before)
        known_lines = {line.text for line in lines_of(before.resume)}
        new_lines = [x.text for x in lines_of(wanted.resume) if x.text not in known_lines]
        if old.is_own_look and not after.is_own_look:
            return Step([], new_lines)
        there = {line.text for line in lines_of(after.state.resume)}
        unused = [text for text in new_lines if text not in there]
        skills = set(wanted.resume.skill_ids) - set(after.state.resume.skill_ids)
        unused += [item.text for item in wanted.additions if item.id in skills]
        new = [item for item in after.state.additions if item not in before.additions]
        known = with_additions(job.profile, [*before.additions, *new])
        reasons = after.state.reasons
        changes = resume_changes(old.data, after.data, known, after.state.resume, reasons)
        return Step(changes, unused)

    def edits(self, job: JobRecord, file: bytes) -> list[ResumeChange]:
        """What Dad has changed in the newest file himself."""
        made, _ = self._write(job, job.state)
        known = with_additions(job.profile, job.state.additions)
        return resume_changes(made.data, file, known, job.state.resume, [])

    def original_words(self, job: JobRecord) -> str:
        """The text of Dad's own resume, before anything was changed for this job."""
        layout, contact = self._layout(job), self._contacts.require()
        data = layout.original() if layout else self._standard_original(job, contact)
        return extract_text("file.docx", data)

    def older_changes(self, job: JobRecord, file: bytes | None) -> list[ResumeChange]:
        """For a resume that an older version of Job Helper has made. The file stays as it is.

        That version did not remember which look it used. The one with more equal lines was it.
        """
        contact, state = self._contacts.require(), job.state
        base = self._standard_original(job, contact)
        originals = [base]
        if (layout := self._layout(job)) is not None:
            originals.append(layout.original())
        after = file or self._standard(job, state, contact)
        found = [
            resume_changes(before, after, job.profile, state.resume, state.reasons, is_old=True)
            for before in (originals if file else [base])
        ]
        return min(found, key=len)

    def _write(self, job: JobRecord, state: ResumeState) -> tuple[_Written, str]:
        """In Dad's own layout if his Word file allows it, else in the one of Job Helper."""
        contact, problem = self._contacts.require(), ""
        try:
            layout = self._layouts.find(job.profile, job.profile_file)
        except LayoutError as error:
            layout = None
            if any(item.kind != "not_word" for item in error.problems):
                problem = (
                    "New resumes have the look of Job Helper, not of your own file. "
                    "My profile says why."
                )
        if layout is not None:
            try:
                data, resume = layout.make(
                    state.resume, self._clock(), state.additions, state.left_out
                )
                written = replace(state, resume=resume)
                return _Written(data, layout.original(), written, is_own_look=True), ""
            except OSError:
                raise  # The disk is full, for example. This is tried again later.
            except Exception as error:  # Word files can be strange, and Dad still needs a resume.
                log_event("own_layout_failed", job_id=job.id, error=error)
                problem = (
                    f"The new words for {job.company} did not fit into your own file. "
                    "So this resume has the look of Job Helper."
                )
        return (
            _Written(
                self._standard(job, state, contact),
                self._standard_original(job, contact),
                state,
                is_own_look=False,
            ),
            problem,
        )

    def _standard(self, job: JobRecord, state: ResumeState, contact: ContactDetails) -> bytes:
        known = with_additions(job.profile, state.additions)
        return make_resume(state.resume, known, contact, self._clock())

    def _standard_original(self, job: JobRecord, contact: ContactDetails) -> bytes:
        """Dad's own resume in the look of Job Helper. It is the same for all jobs of a search."""
        key = job.profile.model_dump_json() + contact.model_dump_json()
        known = self._own_resume
        if known is None or known[0] != key:
            known = key, self._standard(job, ResumeState(base_resume(job.profile)), contact)
            self._own_resume = known
        return known[1]

    def _layout(self, job: JobRecord) -> OwnLayout | None:
        try:
            return self._layouts.find(job.profile, job.profile_file)
        except LayoutError:
            return None

    # --- Cover letters --------------------------------------------------------------------

    def rules(
        self, job: JobRecord, work_authorization: str = "", said: list[str] | None = None
    ) -> Letters:
        """What the letter for this job may say."""
        return Letters(
            with_additions(job.profile, job.state.additions),
            job.title,
            job.company,
            job.location,
            job.description_text,
            work_authorization,
            said or [],
            self._contacts.require(),
        )

    def letter(self, job: JobRecord, letter: CoverLetter) -> bytes:
        facts = LetterFacts(letter, job.title, job.company, job.location)
        return make_letter(facts, self._contacts.require(), self._clock(), self._look(job))

    def _look(self, job: JobRecord) -> Look:
        layout = self._layout(job)
        if layout is None:
            return Look()
        try:
            return look_of(layout.original())
        except Exception as error:  # Only the font. The letter is more important.
            log_event("letter_look_not_found", job_id=job.id, error=error)
            return Look()

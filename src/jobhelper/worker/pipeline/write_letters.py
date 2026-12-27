"""Stage 12: a cover letter for each job, from facts that Dad has approved (SPEC.md 14.6)."""

from __future__ import annotations

from jobhelper.shared.letters import Letters
from jobhelper.shared.models import Contract, CoverLetter
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.research_companies import ResearchResults
from jobhelper.worker.pipeline.score_jobs import ScoredResults
from jobhelper.worker.pipeline.tailor_resumes import CheckedResumes, asker


class WrittenLetters(Contract):
    """One for each scored job. ``None`` means that there is no letter that can be trusted."""

    letters: list[CoverLetter | None]


async def write_letters(context: Context) -> None:
    payload = batch_payload(context)
    scored = context.checkpoint.load("score_jobs", ScoredResults).jobs
    notes = context.checkpoint.load("research_companies", ResearchResults).notes
    resumes = context.checkpoint.load("check_truth", CheckedResumes).resumes
    ask = asker(context)
    letters: list[CoverLetter | None] = []
    for found, note, checked in zip(scored, notes, resumes, strict=True):
        job = found.item.job
        rules = Letters(
            payload.profile,
            job.title,
            job.company,
            job.location,
            job.description_text,
            payload.preferences.work_authorization,
        )
        letter = await rules.write(ask, checked.resume, note.company)
        if letter is None:
            context.warn(
                f"There is no cover letter for {job.company or job.title} yet. "
                "Open the job and ask for one."
            )
        letters.append(letter)
    context.checkpoint.save("write_letters", WrittenLetters, WrittenLetters(letters=letters))

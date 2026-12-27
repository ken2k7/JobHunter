"""Stages 10 and 11: tailor each resume, then check every line (SPEC.md Sections 11.9 and 14.2)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from jobhelper.shared.answers import TailorAnswer
from jobhelper.shared.edits import Sheet
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, ChangeReason, Contract, TailoredResume
from jobhelper.shared.truth import base_resume, check_resume
from jobhelper.shared.writing import Ask, tailor
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.score_jobs import ScoredResults, posting_data


class TailoredAnswers(Contract):
    """One answer for each scored job. ``None`` means that tailoring did not work."""

    answers: list[TailorAnswer | None]


class CheckedResume(Contract):
    resume: TailoredResume
    change_reasons: list[ChangeReason]
    tailored: bool
    replaced_lines: int = 0


class CheckedResumes(Contract):
    resumes: list[CheckedResume]


def asker(context: Context) -> Ask:
    """The work goes on without an answer, unless no answer can come at all."""

    async def ask[ModelT: BaseModel](task: str, model: type[ModelT], **data: Any) -> ModelT | None:
        if not context.ai_allowed:
            return None
        try:
            return await context.ask(task, model, **data)
        except EngineError as error:
            raise_unless_recoverable(error)
        except LimitReachedError as error:
            context.limit_reached(error)
        return None

    return ask


async def tailor_resumes(context: Context) -> None:
    profile = batch_payload(context).profile
    lines = Sheet(base_resume(profile), profile).shown()
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    ask = asker(context)
    answers: list[TailorAnswer | None] = []
    for found in scored.jobs:
        answer = await ask(
            "tailor_resume",
            TailorAnswer,
            resume=lines,
            profile=profile,
            posting=posting_data(found.item.job),
            fit={"reasons": found.fit.reasons, "gaps": found.fit.gaps},
        )
        if answer is None:
            company = found.item.job.company or found.item.job.title
            context.mark_incomplete(f"The resume for {company} was not tailored.")
        answers.append(answer)
    context.checkpoint.save("tailor_resumes", TailoredAnswers, TailoredAnswers(answers=answers))


# --- Stage 11 -----------------------------------------------------------------------------


async def check_one(context: Context, job: CandidateJob, answer: TailorAnswer) -> CheckedResume:
    """Only changes that pass every check get into the resume. The rest stays as Dad wrote it."""
    profile = batch_payload(context).profile
    base = base_resume(profile)
    done = await tailor(asker(context), profile, base, answer, job.description_text)
    if check_resume(done.resume, profile):
        # This cannot happen unless a rule has a mistake. Dad's own resume is always safe.
        log_event("resume_check_failed_twice")
        return CheckedResume(resume=base, change_reasons=[], tailored=True)
    return CheckedResume(
        resume=done.resume,
        change_reasons=done.reasons,
        tailored=True,
        replaced_lines=done.refused,
    )


async def check_truth(context: Context) -> None:
    profile = batch_payload(context).profile
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    answers = context.checkpoint.load("tailor_resumes", TailoredAnswers).answers
    resumes = []
    for found, answer in zip(scored.jobs, answers, strict=True):
        if answer is None:
            original = base_resume(profile)
            resumes.append(CheckedResume(resume=original, change_reasons=[], tailored=False))
            continue
        checked = await check_one(context, found.item.job, answer)
        if checked.replaced_lines:
            lines = "1 line" if checked.replaced_lines == 1 else f"{checked.replaced_lines} lines"
            company = found.item.job.company or found.item.job.title
            context.warn(f"The resume for {company} keeps your own words in {lines}.")
        resumes.append(checked)
    context.checkpoint.save("check_truth", CheckedResumes, CheckedResumes(resumes=resumes))

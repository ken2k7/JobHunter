"""Stages 9 and 10: tailor each resume, then check every line (SPEC.md Sections 11.9 and 14.2)."""

from __future__ import annotations

from collections.abc import Collection

from jobhelper.shared.answers import FixLinesAnswer, TailorAnswer, VerifyAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    CandidateJob,
    ChangeReason,
    CitedText,
    Contract,
    Profile,
    TailoredExperience,
    TailoredResume,
)
from jobhelper.shared.privacy import find_contact_details
from jobhelper.shared.truth import (
    Line,
    base_resume,
    check_line,
    check_resume,
    fact_texts,
    is_original,
    lines_of,
    repair_structure,
    use_original,
)
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.score_jobs import ScoredResults, posting_data
from jobhelper.worker.pipeline.text import contains_words

LONGEST_REASON = 300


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


async def tailor_resumes(context: Context) -> None:
    profile = batch_payload(context).profile
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    answers: list[TailorAnswer | None] = []
    for found in scored.jobs:
        answer = None
        if context.ai_allowed:
            try:
                answer = await context.ask(
                    "tailor_resume",
                    TailorAnswer,
                    profile=profile,
                    posting=posting_data(found.item.job),
                    fit={"reasons": found.fit.reasons, "gaps": found.fit.gaps},
                )
            except EngineError as error:
                raise_unless_recoverable(error)
            except LimitReachedError as error:
                context.limit_reached(error)
        if answer is None:
            company = found.item.job.company or found.item.job.title
            context.mark_incomplete(f"The resume for {company} was not tailored.")
        answers.append(answer)
    context.checkpoint.save("tailor_resumes", TailoredAnswers, TailoredAnswers(answers=answers))


# --- Stage 10 -----------------------------------------------------------------------------


async def _refused_by_ai(context: Context, profile: Profile, lines: list[Line]) -> set[str]:
    """Line IDs that the second AI call does not support. No answer counts as a refusal."""
    if not lines:
        return set()
    names = {line.id for line in lines}
    if not context.ai_allowed:
        return names
    facts = fact_texts(profile)
    cited = {source for line in lines for source in line.source_ids}
    try:
        answer = await context.ask(
            "verify_resume",
            VerifyAnswer,
            cited_facts={source: text for source, text in facts.items() if source in cited},
            sentences=[
                {"sentence_id": line.id, "text": line.text, "source_ids": line.source_ids}
                for line in lines
            ],
        )
    except EngineError as error:
        raise_unless_recoverable(error)
        return names
    except LimitReachedError as error:
        context.limit_reached(error)
        return names
    supported = {check.sentence_id for check in answer.checks if check.result == "supported"}
    refused = {check.sentence_id for check in answer.checks if check.result == "unsupported"}
    return names - (supported - refused)


async def _failing(
    context: Context, profile: Profile, resume: TailoredResume, only: Collection[str] | None = None
) -> dict[str, str]:
    """Lines that fail, with the reason. Code decides first, then the AI may refuse more."""
    facts = fact_texts(profile)
    found: dict[str, str] = {}
    changed = []
    for line in lines_of(resume):
        if only is not None and line.id not in only:
            continue
        problems = check_line(line, profile, None, facts)
        if problems:
            found[line.id] = "; ".join(problem.detail for problem in problems)
            log_event(
                "line_refused", checks=" ".join(sorted({problem.check for problem in problems}))
            )
        elif not is_original(line, profile, facts):
            changed.append(line)
    for name in await _refused_by_ai(context, profile, changed):
        found[name] = "It says more than the facts"
    return found


def replace_lines(resume: TailoredResume, new: dict[str, CitedText]) -> TailoredResume:
    return resume.model_copy(
        update={
            "headline": new.get("headline", resume.headline),
            "summary": [
                new.get(f"summary_{n}", cited) for n, cited in enumerate(resume.summary, start=1)
            ],
            "experience": [
                TailoredExperience(
                    experience_id=job.experience_id,
                    bullets=[
                        new.get(f"{job.experience_id}_{n}", cited)
                        for n, cited in enumerate(job.bullets, start=1)
                    ],
                )
                for job in resume.experience
            ],
        }
    )


async def _fix(
    context: Context, profile: Profile, resume: TailoredResume, failing: dict[str, str]
) -> dict[str, CitedText]:
    """One retry for the failing lines only."""
    if not context.ai_allowed:
        return {}
    facts = fact_texts(profile)
    lines = [line for line in lines_of(resume) if line.id in failing]
    cited = {source for line in lines for source in line.source_ids}
    try:
        answer = await context.ask(
            "fix_lines",
            FixLinesAnswer,
            cited_facts={source: text for source, text in facts.items() if source in cited},
            failing_sentences=[
                {
                    "sentence_id": line.id,
                    "text": line.text,
                    "source_ids": line.source_ids,
                    "problem": failing[line.id],
                }
                for line in lines
            ],
        )
    except EngineError as error:
        raise_unless_recoverable(error)
        return {}
    except LimitReachedError as error:
        context.limit_reached(error)
        return {}
    return {
        line.sentence_id: CitedText(text=line.text, source_ids=line.source_ids)
        for line in answer.lines
        if line.sentence_id in failing
    }


def tidy_reasons(
    reasons: list[ChangeReason], profile: Profile, job: CandidateJob
) -> list[ChangeReason]:
    """Keep reasons about real parts of the resume, and quotes that the posting contains."""
    ids = set(profile.iter_ids())
    kept = []
    for reason in reasons:
        text = " ".join(reason.reason.split())[:LONGEST_REASON]
        if (reason.target_id and reason.target_id not in ids) or find_contact_details(text, None):
            continue
        quoted = reason.requirement
        if quoted and not contains_words(job.description_text, quoted):
            quoted = None
        kept.append(reason.model_copy(update={"reason": text, "requirement": quoted}))
    return kept


async def check_one(context: Context, job: CandidateJob, answer: TailorAnswer) -> CheckedResume:
    profile = batch_payload(context).profile
    today = context.clock().date()
    resume, problems = repair_structure(answer.resume, profile, today)
    for problem in problems:
        log_event("resume_repaired", check=problem.check)
    failing = await _failing(context, profile, resume)
    if failing:
        fixed = await _fix(context, profile, resume, failing)
        if fixed:
            still = await _failing(context, profile, replace_lines(resume, fixed), only=fixed)
            # A refused retry is thrown away with its sources, which may be the wrong ones.
            accepted = {name: cited for name, cited in fixed.items() if name not in still}
            resume = replace_lines(resume, accepted)
            failing = {name: why for name, why in failing.items() if name not in accepted}
    if failing:
        resume = use_original(resume, profile, failing, today)
    if check_resume(resume, profile):
        # This cannot happen unless a rule above has a mistake. Dad's own resume is always safe.
        log_event("resume_check_failed_twice")
        resume = base_resume(profile, today)
    return CheckedResume(
        resume=resume,
        change_reasons=tidy_reasons(answer.change_reasons, profile, job),
        tailored=True,
        replaced_lines=len(failing),
    )


async def check_truth(context: Context) -> None:
    profile = batch_payload(context).profile
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    answers = context.checkpoint.load("tailor_resumes", TailoredAnswers).answers
    resumes = []
    for found, answer in zip(scored.jobs, answers, strict=True):
        if answer is None:
            original = base_resume(profile, context.clock().date())
            resumes.append(CheckedResume(resume=original, change_reasons=[], tailored=False))
            continue
        checked = await check_one(context, found.item.job, answer)
        if checked.replaced_lines:
            lines = "1 line" if checked.replaced_lines == 1 else f"{checked.replaced_lines} lines"
            company = found.item.job.company or found.item.job.title
            context.warn(f"The resume for {company} keeps your own words in {lines}.")
        resumes.append(checked)
    context.checkpoint.save("check_truth", CheckedResumes, CheckedResumes(resumes=resumes))

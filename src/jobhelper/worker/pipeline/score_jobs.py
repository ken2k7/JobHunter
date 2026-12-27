"""Stage 7: score every job, then choose the best ones (SPEC.md Section 11.7)."""

from __future__ import annotations

from collections import Counter, deque
from typing import Any

from jobhelper.shared.answers import JobScore, ScoreAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, Contract, Fit, Preferences, fit_label
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.clean_results import CleanJob, normal_company
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.scams import asks_for_payment, scam_warnings
from jobhelper.worker.pipeline.text import clean_text, fold
from jobhelper.worker.pipeline.verify_postings import VerifiedResults

GROUP_SIZE = 5
POSTING_TEXT = 8000
CALLS_FOR_EACH_JOB = 3  # Company notes, resume and check.
FEWEST_GROUPS = 3
MISSING_QUALIFICATION_CAP = 44
UNVERIFIED_MINIMUM = 75
UNVERIFIED_JOBS = 2
JOBS_PER_COMPANY = 2
STILL_OPEN = "Check this job is still open."


class ScoredJob(Contract):
    item: CleanJob
    fit: Fit


class ScoredResults(Contract):
    jobs: list[ScoredJob]
    removed: dict[str, int]


def posting_data(job: CandidateJob) -> dict[str, Any]:
    """What the AI may read about a posting. It is always sent as data, never as orders."""
    return {
        "candidate_id": job.candidate_id,
        "company": job.company or "not stated",
        "title": job.title,
        "location": job.location or "not stated",
        "salary": job.salary_text or "not stated",
        "employment_type": job.employment_type or "not stated",
        "posted_on": job.posted_on.isoformat() if job.posted_on else "not stated",
        "closes_on": job.closes_on.isoformat() if job.closes_on else "not stated",
        "text": job.description_text[:POSTING_TEXT],
    }


def total(score: JobScore) -> int:
    """Code adds up the parts. The AI never gives the total."""
    points = (
        score.essential_requirements
        + score.relevant_experience
        + score.location_and_authorization
        + score.seniority
        + score.preferences_and_salary
    )
    return (
        min(points, MISSING_QUALIFICATION_CAP) if score.missing_required_qualification else points
    )


def _lines(lines: list[str], limit: int) -> list[str]:
    tidy = [clean_text(line, 400).replace("\n", " ") for line in lines]
    return list(dict.fromkeys(line for line in tidy if line))[:limit]


def things_to_check(job: CandidateJob, score: JobScore, profile_ids: set[str]) -> list[str]:
    """Scam warnings come first, then whether the job is still open."""
    warnings = scam_warnings(job)
    if not warnings:
        warnings = [f"Be careful: {sign}" for sign in _lines(score.scam_signs, 3)]
    unverified = job.verification is None or job.verification.state != "confirmed_open"
    unproven = [
        f"Check that you meet this: {item.requirement}"
        for item in score.requirements
        # "Met" without any proof in the profile is only a guess.
        if item.mandatory and item.result == "met" and not profile_ids & set(item.evidence_ids)
    ]
    elsewhere = [f"The job is in {job.location}."] if "other_city" in job.flags else []
    return _lines(
        [
            *warnings,
            *([STILL_OPEN] if unverified else []),
            *score.check_first,
            *elsewhere,
            *unproven,
        ],
        10,
    )


async def _score_all(context: Context, items: list[CleanJob]) -> dict[str, JobScore]:
    payload = batch_payload(context)
    waiting = deque(items)
    asked: Counter[str] = Counter()
    scores: dict[str, JobScore] = {}
    last_error: EngineError | None = None
    reserve = CALLS_FOR_EACH_JOB * payload.preferences.batch_size
    groups = 0
    while waiting:
        if groups >= FEWEST_GROUPS and context.calls_left <= reserve:
            context.warn(f"{len(waiting)} less likely jobs were not compared with your resume.")
            break
        group = [waiting.popleft() for _ in range(min(GROUP_SIZE, len(waiting)))]
        asked.update(item.job.candidate_id for item in group)
        groups += 1
        try:
            answer = await context.ask(
                "score_jobs",
                ScoreAnswer,
                instructions=payload.instructions,
                profile=payload.profile,
                preferences=payload.preferences,
                postings=[posting_data(item.job) for item in group],
            )
        except EngineError as error:
            raise_unless_recoverable(error)
            last_error = error
            context.mark_incomplete("Some jobs could not be compared with your resume.")
            continue
        except LimitReachedError as error:
            if not scores:
                raise
            context.limit_reached(error)
            break
        wanted = {item.job.candidate_id: item for item in group}
        for score in answer.scores:
            if score.candidate_id in wanted:
                scores.setdefault(score.candidate_id, score)
        # Ask once more about a job that the answer left out.
        waiting.extend(
            item for name, item in wanted.items() if name not in scores and asked[name] < 2
        )
    if last_error and not scores:
        raise last_error
    return scores


def choose(
    items: list[CleanJob],
    scores: dict[str, JobScore],
    preferences: Preferences,
    profile_ids: set[str],
) -> ScoredResults:
    """Weak jobs are dropped. They are never used to fill up a batch."""
    removed: Counter[str] = Counter()
    possible: list[ScoredJob] = []
    for item in items:
        job = item.job
        score = scores.get(job.candidate_id)
        if score is None:
            removed["not_scored"] += 1
            continue
        points = total(score)
        label = fit_label(points)
        unverified = job.verification is None or job.verification.state != "confirmed_open"
        if score.asks_for_payment or asks_for_payment(job.description_text):
            reason = "payment"
        elif score.against_instructions:
            reason = "against_instructions"
        elif label is None:
            missing = score.missing_required_qualification
            reason = "missing_requirement" if missing else "weak_match"
        elif unverified and points < UNVERIFIED_MINIMUM:
            reason = "unverified"
        else:
            reason = ""
        log_event("job_scored", score=points, dropped=reason or None)
        if reason or label is None:
            removed[reason] += 1
            continue
        fit = Fit(
            score=points,
            label=label,
            reasons=_lines(score.reasons, 6),
            gaps=_lines(score.gaps, 6),
            check_first=things_to_check(job, score, profile_ids),
        )
        possible.append(ScoredJob(item=item, fit=fit))

    possible.sort(key=lambda found: (-found.fit.score, found.item.job.canonical_url))
    chosen: list[ScoredJob] = []
    companies: Counter[str] = Counter()
    open_unknown = 0
    for found in possible:
        job = found.item.job
        company = normal_company(job.company) or fold(job.canonical_url)
        unverified = STILL_OPEN in found.fit.check_first
        if len(chosen) >= preferences.batch_size:
            removed["not_in_best"] += 1
        elif companies[company] >= JOBS_PER_COMPANY:
            removed["same_company"] += 1
        elif unverified and open_unknown >= UNVERIFIED_JOBS:
            removed["unverified"] += 1
        else:
            companies[company] += 1
            open_unknown += unverified
            chosen.append(found)
    counts = {reason: number for reason, number in sorted(removed.items()) if number}
    return ScoredResults(jobs=chosen, removed=counts)


async def score_jobs(context: Context) -> None:
    payload = batch_payload(context)
    items = context.checkpoint.load("verify_postings", VerifiedResults).jobs
    scores = await _score_all(context, items)
    results = choose(items, scores, payload.preferences, set(payload.profile.iter_ids()))
    context.checkpoint.save("score_jobs", ScoredResults, results)
    context.count(selected=len(results.jobs))

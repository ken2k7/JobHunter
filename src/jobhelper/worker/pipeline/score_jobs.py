"""Stage 7: score every job, then choose the best ones (SPEC.md Section 11.7)."""

from __future__ import annotations

import math
from collections import Counter, deque
from typing import Any

from pydantic import Field

from jobhelper.shared.answers import JobScore, ScoreAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, Contract, Fit, Preferences, fit_label
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.clean_results import CleanJob, normal_company
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.scams import asks_for_payment, scam_warnings
from jobhelper.worker.pipeline.search_boards import shown_by
from jobhelper.worker.pipeline.text import clean_text, fold
from jobhelper.worker.pipeline.verify_postings import VerifiedResults, is_open

GROUP_SIZE = 5
POSTING_TEXT = 8000
CALLS_FOR_EACH_JOB = 7  # Company notes, resume, letter, their checks and corrections.
FEWEST_GROUPS = 3
# When this many good jobs for each wanted one are found, the less likely ones are not compared.
ENOUGH_GOOD = 1.5
FEWEST_COMPARED = 2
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


class Scores(Contract):
    """The answers for one round of searching."""

    answers: list[JobScore]
    not_compared: list[str] = Field(default_factory=list)
    enough: bool = False  # Comparing stopped because enough good jobs were found.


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
            *([] if is_open(job) else [STILL_OPEN]),
            *score.check_first,
            *elsewhere,
            *unproven,
        ],
        10,
    )


def _to_check(job: CandidateJob) -> bool:
    """Nothing shows that this job is still open: no page of its own and no job board."""
    return not is_open(job) and not shown_by(job)


def _company(job: CandidateJob) -> str:
    return normal_company(job.company) or fold(job.canonical_url)


def good_ones(jobs: list[ScoredJob]) -> int:
    """How many strong and good jobs there are, with two of one company at most."""
    companies = Counter(_company(found.item.job) for found in jobs if found.fit.label != "stretch")
    return sum(min(number, JOBS_PER_COMPANY) for number in companies.values())


def judge_fit(item: CleanJob, score: JobScore, profile_ids: set[str]) -> ScoredJob | str:
    """The job with its fit, or why it is left out."""
    job = item.job
    points = total(score)
    label = fit_label(points)
    if score.asks_for_payment or asks_for_payment(job.description_text):
        return "payment"
    if score.against_instructions:
        return "against_instructions"
    if label is None:
        return "missing_requirement" if score.missing_required_qualification else "weak_match"
    if _to_check(job) and points < UNVERIFIED_MINIMUM:
        return "unverified"
    fit = Fit(
        score=points,
        label=label,
        reasons=_lines(score.reasons, 6),
        gaps=_lines(score.gaps, 6),
        check_first=things_to_check(job, score, profile_ids),
    )
    return ScoredJob(item=item, fit=fit)


def calls_for_resumes(context: Context) -> int:
    """AI calls that comparing must leave. A small limit of the Helper's own is shared equally."""
    size = batch_payload(context).preferences.batch_size
    return min(CALLS_FOR_EACH_JOB * size, context.config.limits.ai_calls // 2)


async def compare(context: Context, items: list[CleanJob]) -> Scores:
    """The most likely jobs first, until enough good ones are found or a limit is near."""
    payload = batch_payload(context)
    size = payload.preferences.batch_size
    profile_ids = set(payload.profile.iter_ids())
    waiting = deque(items)
    asked: Counter[str] = Counter()
    scores: dict[str, JobScore] = {}
    good: list[ScoredJob] = []
    last_error: EngineError | None = None
    keep = 0 if context.extra else calls_for_resumes(context)  # Another round kept them already.
    groups = 0
    enough = False
    while waiting:
        enough = len(scores) >= FEWEST_COMPARED * size and (
            good_ones(good) >= math.ceil(ENOUGH_GOOD * size)
        )
        if enough:
            break
        no_room = context.calls_left <= keep or context.seconds_until(1) <= 0
        if groups >= FEWEST_GROUPS and no_room:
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
            waiting.extend(group)
            break
        wanted = {item.job.candidate_id: item for item in group}
        for score in answer.scores:
            item = wanted.get(score.candidate_id)
            if item is None or score.candidate_id in scores:
                continue
            scores[score.candidate_id] = score
            if isinstance(found := judge_fit(item, score, profile_ids), ScoredJob):
                good.append(found)
        # Ask once more about a job that the answer left out.
        waiting.extend(
            item for name, item in wanted.items() if name not in scores and asked[name] < 2
        )
    if last_error and not scores:
        raise last_error
    return Scores(
        answers=list(scores.values()),
        not_compared=[item.job.candidate_id for item in waiting],
        enough=enough,
    )


def _best_first(found: ScoredJob) -> tuple[int, bool, str]:
    job = found.item.job
    return -found.fit.score, not is_open(job), job.canonical_url


def _pick(possible: list[ScoredJob], size: int) -> tuple[list[ScoredJob], Counter[str]]:
    """Strong and good jobs first. A stretch only fills a place that is still free."""
    removed: Counter[str] = Counter()
    chosen: list[ScoredJob] = []
    same_company: list[ScoredJob] = []
    companies: Counter[str] = Counter()
    to_check = 0

    def take(found: ScoredJob, *, any_company: bool = False) -> None:
        nonlocal to_check
        job = found.item.job
        if len(chosen) >= size:
            removed["not_in_best"] += 1
        elif companies[_company(job)] >= JOBS_PER_COMPANY and not any_company:
            same_company.append(found)
        elif _to_check(job) and to_check >= UNVERIFIED_JOBS:
            removed["unverified"] += 1
        else:
            companies[_company(job)] += 1
            to_check += _to_check(job)
            chosen.append(found)

    ranked = sorted(possible, key=_best_first)
    for found in ranked:
        if found.fit.label != "stretch":
            take(found)
    # A third good job of one company is better than a stretch somewhere else.
    more, same_company = same_company, []
    for found in more:
        if len(chosen) < size:
            take(found, any_company=True)
        else:
            same_company.append(found)
    for found in ranked:
        if found.fit.label == "stretch":
            take(found)
    removed["same_company"] += len(same_company)
    return sorted(chosen, key=_best_first), removed


def choose(
    items: list[CleanJob],
    scores: Scores,
    preferences: Preferences,
    profile_ids: set[str],
) -> ScoredResults:
    """Weak jobs are dropped. They are never used to fill up a batch."""
    answers = {score.candidate_id: score for score in scores.answers}
    not_compared = set(scores.not_compared)
    dropped: Counter[str] = Counter()
    possible: list[ScoredJob] = []
    for item in items:
        name = item.job.candidate_id
        if name not in answers:
            dropped["not_compared" if name in not_compared else "not_scored"] += 1
            continue
        found = judge_fit(item, answers[name], profile_ids)
        reason = found if isinstance(found, str) else None
        log_event("job_scored", score=total(answers[name]), dropped=reason)
        if isinstance(found, str):
            dropped[found] += 1
        else:
            possible.append(found)
    chosen, removed = _pick(possible, preferences.batch_size)
    removed.update(dropped)
    counts = {reason: number for reason, number in sorted(removed.items()) if number}
    return ScoredResults(jobs=chosen, removed=counts)


async def score_jobs(context: Context) -> None:
    payload = batch_payload(context)
    items = context.checkpoint.load("verify_postings", VerifiedResults).jobs
    scores = await compare(context, items)
    context.checkpoint.save("scores", Scores, scores)
    results = choose(items, scores, payload.preferences, set(payload.profile.iter_ids()))
    if left := len(scores.not_compared):
        some = "1 less likely job was" if left == 1 else f"{left} less likely jobs were"
        why = " I already had enough good ones." if scores.enough else ""
        context.warn(f"{some} not compared with your resume.{why}")
    context.checkpoint.save("score_jobs", ScoredResults, results)
    context.count(selected=len(results.jobs))

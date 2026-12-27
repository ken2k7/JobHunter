"""Stage 6: open every job page and record what it shows (SPEC.md Section 11.6)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from pydantic import Field, ValidationError

from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, Contract, Verification
from jobhelper.worker.context import VERIFY_SHARE, Context, run_all
from jobhelper.worker.pipeline.clean_results import (
    CleanJob,
    CleanResults,
    fingerprint,
    group_repeats,
    listings,
    mismatch,
    unknowns,
)
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.search_boards import shown_by
from jobhelper.worker.pipeline.urls import clean_url, is_job_board, url_key
from jobhelper.worker.services import Services
from jobhelper.worker.sources.ats.base import LISTED
from jobhelper.worker.sources.generic_page import PostingDetails, read_posting
from jobhelper.worker.sources.web import MANUAL_CHECK_CODES, FetchError, Page, open_page
from jobhelper.worker.verify.evidence import Verdict, judge

MIN_TEXT = 300
PAGES_PER_JOB = 3


class VerifiedResults(Contract):
    jobs: list[CleanJob]
    removed: dict[str, int]
    # Jobs that could fit, but whose text nobody could read. Another round looks for their own page.
    unread: list[CleanJob] = Field(default_factory=list)


@dataclass
class _Checked:
    item: CleanJob
    verdict: Verdict = field(
        default_factory=lambda: Verdict("unverified", "There wasn't enough time to open the page.")
    )
    finished: bool = False


def _pages_to_open(item: CleanJob) -> list[str]:
    """The employer's page first, then the application page, then copies on other websites."""
    job = item.job
    urls = [job.canonical_url]
    if job.apply_url and not is_job_board(job.apply_url):
        urls.append(job.apply_url)
    unique = {url_key(url): url for url in reversed([*urls, *item.other_urls])}
    return list(reversed(unique.values()))[:PAGES_PER_JOB]


def use_page(job: CandidateJob, page: Page, details: PostingDetails) -> CandidateJob:
    """Prefer what the page says. Facts that it leaves out stay as they were."""
    changes: dict[str, object] = {}
    if len(details.description_text) >= max(MIN_TEXT, len(job.description_text) // 2):
        changes["description_text"] = details.description_text
    for name in ("posted_on", "closes_on", "salary_text", "employment_type", "location"):
        value = getattr(details, name)
        if value and (details.structured or getattr(job, name) is None):
            changes[name] = value
    changes["employer_job_id"] = job.employer_job_id or details.employer_job_id
    if details.company and (not job.company or job.source == "web_research"):
        changes["company"] = details.company
    # Prefer the employer's own application page to a job board's.
    has_own = job.apply_url is not None and not is_job_board(job.apply_url)
    if details.apply_url and not has_own and not is_job_board(details.apply_url):
        changes["apply_url"] = clean_url(details.apply_url)
    try:
        return CandidateJob.model_validate({**job.model_dump(), **changes})
    except ValidationError:
        return job  # The page contains an unusable address or date.


async def _verify_one(context: Context, checked: _Checked) -> None:
    services: Services = context.services
    today = context.clock().date()
    item = checked.item
    listed = LISTED in item.job.flags
    best: Verdict | None = None
    for url in _pages_to_open(item):
        job = item.job
        try:
            page = await open_page(services.web, url)
        except FetchError as error:
            refused = error.code in MANUAL_CHECK_CODES
            verdict = Verdict(
                "unverified",
                "The website does not allow automatic checks."
                if refused
                else "The job page did not open.",
            )
        else:
            details = read_posting(page.text, page.final_url)
            if job.source == "web_research" and (details.structured or not job.title):
                # The AI only suggested this page, so the page itself names the job.
                job = job.model_copy(
                    update={
                        "title": details.title or job.title,
                        "company": details.company or job.company,
                    }
                )
            verdict = judge(job, page, details, today, listed=listed)
            if verdict.is_this_job and (best is None or not best.is_this_job):
                item.job = use_page(job, page, details)
                item.posting_url = url
        if verdict.state == "confirmed_open":
            item.posting_url = url
            best = verdict
            break
        if verdict.state == "closed":
            best = verdict
            if not is_job_board(url):
                break  # The employer decides. A copy elsewhere may simply be old.
        elif best is None or (verdict.is_this_job and best.state != "closed"):
            best = verdict
    checked.verdict = best or checked.verdict
    checked.finished = True


def _reason_to_drop(checked: _Checked, context: Context) -> str | None:
    job = checked.item.job
    if checked.verdict.state == "closed":
        return "closed"
    if job.source == "web_research" and not checked.verdict.is_this_job:
        return "not_found"  # The AI suggested it, but no page shows it.
    reason = mismatch(job, batch_payload(context).preferences, context.clock().date())
    if reason is None and len(job.description_text) < MIN_TEXT:
        return "too_little_text"
    return reason


def _one_job(items: list[CleanJob]) -> CleanJob:
    """The copy whose page is open, with everything that is known about who listed the job."""
    best = min(items, key=lambda item: not is_open(item.job))
    job = best.job
    job.flags = list(
        dict.fromkeys([*listings(flag for item in items for flag in item.job.flags), *job.flags])
    )
    boards = shown_by(job)
    if job.verification and not is_open(job) and boards:
        # It says something about the job, even when the program may not open its page.
        shown = f"{' and '.join(boards)} showed this job in this search."
        job.verification.evidence = f"{shown} {job.verification.evidence}"
    return best


async def verify_postings(context: Context) -> None:
    payload = batch_payload(context)
    wanted = payload.preferences.locations
    found = context.checkpoint.load("clean_results", CleanResults)
    work = [_Checked(item) for item in found.jobs]
    # The fetcher limits how many websites and pages are open at once.
    finished = await run_all(
        context,
        [_verify_one(context, checked) for checked in work],
        at_once=max(len(work), 1),
        share=VERIFY_SHARE,
    )
    if not finished:
        context.mark_incomplete("There wasn't enough time to check every job page.")

    removed: Counter[str] = Counter()
    unread: list[CleanJob] = []
    kept: dict[int, CleanJob] = {}
    for checked in work:
        item = checked.item
        reason = _reason_to_drop(checked, context)
        log_event("job_checked", state=checked.verdict.state, dropped=reason)
        if reason:
            removed[reason] += 1
            if reason == "too_little_text" and item.job.company:
                unread.append(item)
            continue
        item.job.verification = Verification(
            state=checked.verdict.state,
            checked_at=context.clock(),
            evidence=checked.verdict.evidence,
        )
        item.job.flags = unknowns(item.job, payload.preferences)
        item.fingerprint = fingerprint(item.job, wanted)
        item.posting_url = item.posting_url or item.job.canonical_url
        kept[id(item.job)] = item

    # A page can show that two results are the same job, or that Dad already has it.
    known = {job.fingerprint for job in payload.known_jobs}
    result: list[CleanJob] = []
    for group in group_repeats([item.job for item in kept.values()], wanted):
        items = [kept[id(job)] for job in group]
        removed["duplicate"] += len(items) - 1
        if any(item.fingerprint in known for item in items):
            removed["known"] += 1
        else:
            result.append(_one_job(items))
    order = {id(item): number for number, item in enumerate(found.jobs)}
    result.sort(key=lambda item: order[id(item)])
    counts = {reason: number for reason, number in sorted(removed.items()) if number}
    results = VerifiedResults(jobs=result, removed=counts, unread=unread)
    context.checkpoint.save("verify_postings", VerifiedResults, results)
    context.count(open=sum(is_open(item.job) for item in result))


def is_open(job: CandidateJob) -> bool:
    return job.verification is not None and job.verification.state == "confirmed_open"

"""Stage 12: turn the saved work into result files (SPEC.md Sections 8.5, 9.7 and 11.10)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    BatchCounts,
    BatchResult,
    CandidateJob,
    Contract,
    FinalJob,
    Verification,
)
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.check_employers import EmployerResults, check_employers
from jobhelper.worker.pipeline.clean_results import CleanResults, clean_results
from jobhelper.worker.pipeline.plan_searches import batch_payload, plan_searches
from jobhelper.worker.pipeline.research_companies import ResearchResults, research_companies
from jobhelper.worker.pipeline.score_jobs import ScoredResults, score_jobs
from jobhelper.worker.pipeline.search_boards import SourceResults, search_boards
from jobhelper.worker.pipeline.tailor_resumes import CheckedResumes, check_truth, tailor_resumes
from jobhelper.worker.pipeline.verify_postings import VerifiedResults, verify_postings
from jobhelper.worker.pipeline.web_research import web_research
from jobhelper.worker.pipeline.write_letters import WrittenLetters, write_letters
from jobhelper.worker.runner import NothingFinishedError, Plan, Stage


class PackagedBatch(Contract):
    result: BatchResult
    jobs: list[FinalJob]
    postings: list[str]


def _number(count: int, one: str, many: str) -> str:
    return f"1 {one}" if count == 1 else f"{count} {many}"


def summary_text(jobs: list[FinalJob], counts: BatchCounts, wanted: int, *, partial: bool) -> str:
    """One paragraph that Dad reads first."""
    looked = f"I looked at {_number(counts.unique, 'job', 'different jobs')}"
    if not jobs:
        text = f"{looked}, but none fit you well enough this time."
    else:
        strong = sum(job.fit.label == "strong" for job in jobs)
        text = f"I found {_number(len(jobs), 'job', 'jobs')} for you"
        if len(jobs) == 1:
            text += ", and it is a strong match." if strong else "."
        elif strong:
            verb = "is a strong match" if strong == 1 else "are strong matches"
            text += f", and {strong} of them {verb}."
        else:
            text += "."
        text += f" {looked}, and {counts.open} were clearly still open."
        if len(jobs) < wanted:
            text += f" You asked for {wanted}, but I left out jobs that didn't fit well enough."
    if partial:
        text += " Some of the search did not finish. The notes below say what is missing."
    return text


def posting_text(job: CandidateJob) -> str:
    """The saved copy of the posting, in case the website removes it."""
    lines = [
        job.title,
        job.company or "Company not named",
        job.location or "Location not stated",
        job.canonical_url,
        "",
        job.description_text,
        "",
    ]
    return "\n".join(lines)


def _final_jobs(context: Context) -> tuple[list[FinalJob], list[str]]:
    load = context.checkpoint.load
    scored = load("score_jobs", ScoredResults).jobs
    notes = load("research_companies", ResearchResults).notes
    resumes = load("check_truth", CheckedResumes).resumes
    jobs, postings = [], []
    letters = load("write_letters", WrittenLetters).letters
    for number, (found, note, checked, letter) in enumerate(
        zip(scored, notes, resumes, letters, strict=True), start=1
    ):
        item, job = found.item, found.item.job
        key = f"job_{number:02d}"
        jobs.append(
            FinalJob(
                job_key=key,
                fingerprint=item.fingerprint,
                company=job.company or "Company not named",
                title=job.title,
                location=job.location,
                posting_url=item.posting_url or job.source_url,
                apply_url=job.apply_url,
                canonical_url=job.canonical_url,
                source=job.source,
                posted_on=job.posted_on,
                closes_on=job.closes_on,
                salary_text=job.salary_text,
                verification=job.verification
                or Verification(
                    state="unverified", checked_at=context.clock(), evidence="Not checked"
                ),
                fit=found.fit,
                notes=note,
                resume=checked.resume,
                change_reasons=checked.change_reasons,
                cover_letter=letter,
                posting_file=f"postings/{key}.txt",
            )
        )
        postings.append(posting_text(job))
    return jobs, postings


async def package(context: Context) -> None:
    load = context.checkpoint.load
    state = context.checkpoint.state
    boards = load("search_boards", SourceResults)
    employers = load("check_employers", EmployerResults)
    web = load("web_research", SourceResults)
    failures = [*boards.failures, *web.failures]
    removed: Counter[str] = Counter()
    for reasons in (
        load("clean_results", CleanResults).removed,
        load("verify_postings", VerifiedResults).removed,
        load("score_jobs", ScoredResults).removed,
    ):
        removed.update(reasons)
    jobs, postings = _final_jobs(context)
    # The time can also run out without an AI call that would have noticed it.
    if not jobs and (state.limit_reached or context.seconds_left <= 0):
        raise NothingFinishedError(
            "limit_reached", "This search took too long and found nothing in time."
        )
    if not jobs and not state.counts.found and state.incomplete:
        raise NothingFinishedError(
            "no_sources", "I couldn't reach the job websites. Please try again later."
        )
    if not jobs and removed["not_scored"]:
        raise NothingFinishedError(
            "not_scored", "I found jobs but couldn't compare them with your resume."
        )
    counts = BatchCounts(
        found=state.counts.found,
        unique=state.counts.unique,
        open=state.counts.open,
        selected=len(jobs),
        removed={reason: number for reason, number in sorted(removed.items()) if number},
    )
    wanted = batch_payload(context).preferences.batch_size
    result = BatchResult(
        summary=summary_text(jobs, counts, wanted, partial=state.incomplete),
        counts=counts,
        searches=list(dict.fromkeys([*boards.searches, *web.searches])),
        failed_sources=failures,
        employer_checks=employers.checks,
        warnings=state.warnings,
        job_files=[f"jobs/{job.job_key}.json" for job in jobs],
    )
    context.checkpoint.save(
        "package", PackagedBatch, PackagedBatch(result=result, jobs=jobs, postings=postings)
    )
    log_event("batch_packaged", jobs=len(jobs), partial=state.incomplete)


def _collect(context: Context) -> Mapping[str, bytes]:
    batch = context.checkpoint.load("package", PackagedBatch)
    files = {"batch.json": batch.result.model_dump_json(indent=1).encode()}
    for job, posting in zip(batch.jobs, batch.postings, strict=True):
        files[f"jobs/{job.job_key}.json"] = job.model_dump_json(indent=1).encode()
        files[job.posting_file] = posting.encode()
    return files


# The messages are what Dad sees (Section 11).
BATCH_PLAN = Plan(
    stages=[
        Stage("plan_searches", "Planning the search", plan_searches),
        Stage("search_boards", "Searching job websites", search_boards),
        Stage("check_employers", "Checking company websites", check_employers),
        Stage("web_research", "Looking for jobs others miss", web_research),
        Stage("clean_results", "Removing repeats", clean_results),
        Stage("verify_postings", "Checking that jobs are still open", verify_postings),
        Stage("score_jobs", "Choosing the best matches", score_jobs),
        Stage("research_companies", "Learning about each company", research_companies),
        Stage("tailor_resumes", "Tailoring your resume", tailor_resumes),
        Stage("check_truth", "Checking every resume line", check_truth),
        Stage("write_letters", "Writing your cover letters", write_letters),
        Stage("package", "Finishing up", package),
    ],
    collect=_collect,
)

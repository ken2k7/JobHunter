"""Stage 2: search the job boards (SPEC.md Section 11.2)."""

from __future__ import annotations

import asyncio

from pydantic import Field

from jobhelper.shared.answers import PlannedSearch
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, Contract, SourceFailure
from jobhelper.worker.context import Context
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import (
    RESULTS_PER_BATCH,
    BoardQuery,
    boards_for_country,
)

FAILURES_BEFORE_STOP = 2
BOARD_NAMES = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "bayt": "Bayt",
    "naukri": "Naukri",
    "seek": "SEEK",
    "hellowork": "HelloWork",
    "bdjobs": "BDJobs",
    "zip_recruiter": "ZipRecruiter",
}


class SourceResults(Contract):
    """What stages 2, 3 and 4 each save."""

    jobs: list[CandidateJob]
    failures: list[SourceFailure]
    searches: list[str] = Field(default_factory=list)


async def _search_one_board(
    context: Context, board: str, searches: list[PlannedSearch]
) -> tuple[dict[str, CandidateJob], SourceFailure | None]:
    """One request at a time, with a pause between them."""
    services: Services = context.services
    preferences = batch_payload(context).preferences
    name = BOARD_NAMES[board]
    found: dict[str, CandidateJob] = {}
    failed_in_a_row = 0
    for number, search in enumerate(searches):
        context.cancel.raise_if_cancelled()
        if len(found) >= RESULTS_PER_BATCH or context.seconds_left <= 0:
            break
        if number:
            await context.sleep(services.board_pause())
            context.cancel.raise_if_cancelled()
        page = await services.boards.search(
            board,
            BoardQuery(
                title=search.title,
                city=search.city,
                country=search.country,
                posted_within_days=preferences.posted_within_days,
                remote_only=preferences.remote == "remote",
                read_descriptions=context.config.sources.linkedin_descriptions,
            ),
        )
        for job in page.jobs:
            if len(found) < RESULTS_PER_BATCH:
                found.setdefault(job.source_url, job)
        log_event("board_searched", board=board, state=page.state, jobs=len(page.jobs))
        if page.state == "blocked":
            return found, SourceFailure(source=name, reason="It stopped answering our searches.")
        failed_in_a_row = failed_in_a_row + 1 if page.state == "failed" else 0
        if failed_in_a_row >= FAILURES_BEFORE_STOP:
            return found, SourceFailure(source=name, reason="It could not be searched.")
    return found, None


async def search_boards(context: Context) -> None:
    searches = context.checkpoint.load("plan_searches", list[PlannedSearch])
    by_board: dict[str, list[PlannedSearch]] = {}
    for search in searches:
        for board in boards_for_country(search.country, context.config.boards):
            by_board.setdefault(board, []).append(search)
    outcomes = await asyncio.gather(
        *(_search_one_board(context, board, planned) for board, planned in by_board.items())
    )
    jobs = [job for found, _ in outcomes for job in found.values()]
    failures = [failure for _, failure in outcomes if failure is not None]
    for failure in failures:
        context.mark_incomplete(f"{failure.source} could not be fully checked.")
    results = SourceResults(
        jobs=jobs,
        failures=failures,
        searches=[f"{s.title} in {s.city or s.country}" for s in searches] if by_board else [],
    )
    context.checkpoint.save("search_boards", SourceResults, results)
    context.count(found=len(jobs))

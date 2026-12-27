"""Stage 2: search the job boards (SPEC.md Section 11.2)."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import Field

from jobhelper.shared.answers import PlannedSearch
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import CandidateJob, Contract, SourceFailure
from jobhelper.worker.context import SEARCH_SHARE, Context, run_all
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import (
    FEWEST_RESULTS,
    RESULTS_PER_BATCH,
    RESULTS_PER_SEARCH,
    TEXT_ON_JOB_PAGE,
    BoardQuery,
    boards_for_country,
)

FAILURES_BEFORE_STOP = 2
ON_BOARD = "on_board:"  # A flag. The name of the board that showed the job follows.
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
    stopped: list[str] = Field(default_factory=list)  # Boards that refuse more searches for now.


def shown_by(job: CandidateJob) -> list[str]:
    """The job boards that listed this job in this search."""
    names = [flag.removeprefix(ON_BOARD) for flag in job.flags if flag.startswith(ON_BOARD)]
    return [BOARD_NAMES.get(name, name) for name in names]


@dataclass
class _BoardWork:
    """Jobs are stored here as they arrive, so a time limit does not lose them."""

    jobs: dict[str, CandidateJob] = field(default_factory=dict)
    problem: str | None = "There wasn't enough time to finish searching it."
    stopped: bool = False


async def _search_one_board(
    context: Context, board: str, searches: list[PlannedSearch], work: _BoardWork
) -> None:
    """One request at a time, with a pause between them."""
    services: Services = context.services
    preferences = batch_payload(context).preferences
    failed_in_a_row = 0
    read_descriptions = board in TEXT_ON_JOB_PAGE and (
        board != "linkedin" or context.config.sources.linkedin_descriptions
    )
    for number, search in enumerate(searches):
        left = RESULTS_PER_BATCH - len(work.jobs)
        if left <= 0:
            break
        # An even share, so that the last title or city counts as much as the first.
        share = left // (len(searches) - number)
        if number:
            await context.sleep(services.board_pause())
        page = await services.boards.search(
            board,
            BoardQuery(
                title=search.title,
                city=search.city,
                country=search.country,
                posted_within_days=preferences.posted_within_days,
                remote_only=preferences.remote == "remote",
                read_descriptions=read_descriptions,
                results=min(max(share, FEWEST_RESULTS), RESULTS_PER_SEARCH),
            ),
        )
        for job in page.jobs:
            if len(work.jobs) < RESULTS_PER_BATCH:
                seen = job.model_copy(update={"flags": [*job.flags, f"{ON_BOARD}{board}"]})
                work.jobs.setdefault(job.source_url, seen)
        read_descriptions = read_descriptions and not page.refused_texts
        log_event("board_searched", board=board, state=page.state, jobs=len(page.jobs))
        if page.state == "blocked":
            work.problem = "It stopped answering our searches."
            work.stopped = True
            return
        failed_in_a_row = failed_in_a_row + 1 if page.state == "failed" else 0
        if failed_in_a_row >= FAILURES_BEFORE_STOP:
            work.problem = "It could not be searched."
            work.stopped = True
            return
    # A single search that failed does not mean that the board was checked.
    work.problem = "It could not be searched." if failed_in_a_row == len(searches) else None


async def search_boards(context: Context) -> None:
    searches = context.checkpoint.load("plan_searches", list[PlannedSearch])
    by_board: dict[str, list[PlannedSearch]] = {}
    for search in searches:
        for board in boards_for_country(search.country, context.config.boards):
            by_board.setdefault(board, []).append(search)
    work = {board: _BoardWork() for board in by_board}
    await run_all(
        context,
        [_search_one_board(context, board, by_board[board], work[board]) for board in by_board],
        at_once=len(BOARD_NAMES),
        share=SEARCH_SHARE,
    )
    failures = [
        SourceFailure(source=BOARD_NAMES[board], reason=done.problem)
        for board, done in work.items()
        if done.problem
    ]
    for failure in failures:
        context.mark_incomplete(f"{failure.source} could not be fully checked.")
    results = SourceResults(
        jobs=[job for done in work.values() for job in done.jobs.values()],
        failures=failures,
        searches=[f"{s.title} in {s.city or s.country}" for s in searches] if by_board else [],
        stopped=[board for board, done in work.items() if done.stopped],
    )
    context.checkpoint.save("search_boards", SourceResults, results)
    context.count(found=len(results.jobs))

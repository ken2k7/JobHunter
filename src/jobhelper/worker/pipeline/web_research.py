"""Stage 4: ask the AI for jobs that the other searches missed (SPEC.md Section 11.4).

It returns possible addresses only. Nothing is trusted until stage 6 opens the page.
"""

from __future__ import annotations

import hashlib
import re

from jobhelper.shared.answers import PossibleJob, WebResearchAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.models import CandidateJob, SourceFailure
from jobhelper.worker.context import (
    SEARCH_SHARE,
    Context,
    LimitReachedError,
    raise_unless_recoverable,
)
from jobhelper.worker.pipeline.briefs import research_briefs
from jobhelper.worker.pipeline.check_employers import EmployerResults
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.search_boards import SourceResults
from jobhelper.worker.pipeline.simple_requests import valid_url
from jobhelper.worker.pipeline.text import clean_text
from jobhelper.worker.pipeline.urls import is_job_board

KNOWN_URLS = 150
JOBS_PER_SEARCH = 20
# The prompt leaves these out already, so their many addresses would only take room.
_LEFT_OUT = re.compile(r"//(?:[\w-]+\.)*(?:linkedin|indeed)\.", re.IGNORECASE)
BRIEFS = "briefs"  # What another round of searching planned for itself.


def to_candidate(found: PossibleJob) -> CandidateJob | None:
    url = valid_url(found.url)
    if url is None:
        return None
    return CandidateJob(
        candidate_id=f"web_research-{hashlib.sha256(url.encode()).hexdigest()[:12]}",
        source="web_research",
        source_url=url,
        canonical_url=url,
        company=clean_text(found.company, 200),
        title=clean_text(found.title, 200),
        location=clean_text(found.location, 200) or None,
    )


async def web_research(context: Context) -> None:
    payload = batch_payload(context)
    results = SourceResults(jobs=[], failures=[])
    boards = context.checkpoint.load("search_boards", SourceResults)
    employers = context.checkpoint.load("check_employers", EmployerResults)
    found_now = (job.canonical_url for job in (*employers.jobs, *boards.jobs))
    known = dict.fromkeys([*found_now, *(job.canonical_url for job in payload.known_jobs)])
    others = [url for url in known if not _LEFT_OUT.search(url)]
    to_skip = sorted(others, key=is_job_board)[:KNOWN_URLS]  # Employers' own pages first.
    summary = {
        "headline": payload.profile.headline,
        "summary": [fact.text for fact in payload.profile.summary_facts],
        "skills": [skill.name for skill in payload.profile.skills],
    }
    jobs: dict[str, CandidateJob] = {}
    problem: str | None = None
    briefs: list[str] = []
    if context.config.sources.web_research:
        planned = context.checkpoint.has(BRIEFS)
        briefs = (
            context.checkpoint.load(BRIEFS, list[str])
            if planned
            else research_briefs(payload.preferences)
        )
    for brief in briefs:
        if not context.ai_allowed or context.seconds_until(SEARCH_SHARE) <= 0:
            problem = "There wasn't enough time to finish."
            break
        try:
            answer = await context.ask(
                "web_research",
                WebResearchAnswer,
                allow_web=True,
                brief=brief,
                known_urls=to_skip,
                instructions=payload.instructions,
                profile_summary=summary,
                preferences=payload.preferences,
            )
        except EngineError as error:
            raise_unless_recoverable(error)
            problem = "Some of these searches did not finish."
            continue
        except LimitReachedError as error:
            context.limit_reached(error)
            problem = "There wasn't enough time to finish."
            break
        for found in answer.jobs[:JOBS_PER_SEARCH]:
            job = to_candidate(found)
            if job and job.canonical_url not in known:
                jobs.setdefault(job.canonical_url, job)
    if problem:
        results.failures.append(SourceFailure(source="Web search", reason=problem))
        context.mark_incomplete("The wider web search did not finish.")
    results.jobs = list(jobs.values())
    results.searches = briefs
    context.checkpoint.save("web_research", SourceResults, results)
    context.count_found(len(results.jobs))

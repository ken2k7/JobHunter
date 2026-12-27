"""Stage 4: ask the AI for jobs that the other searches missed (SPEC.md Section 11.4).

It returns possible addresses only. Nothing is trusted until stage 6 opens the page.
"""

from __future__ import annotations

import hashlib

from jobhelper.shared.answers import PossibleJob, WebResearchAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.models import CandidateJob, Preferences, SourceFailure
from jobhelper.worker.context import (
    SEARCH_SHARE,
    Context,
    LimitReachedError,
    raise_unless_recoverable,
)
from jobhelper.worker.pipeline.check_employers import EmployerResults
from jobhelper.worker.pipeline.locations import GULF
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.search_boards import SourceResults
from jobhelper.worker.pipeline.simple_requests import valid_url
from jobhelper.worker.pipeline.text import clean_text, fold_country

KNOWN_URLS = 150
JOBS_PER_SEARCH = 20


def research_briefs(preferences: Preferences) -> list[str]:
    """Up to three focused searches: role variants, local employers and other job boards."""
    roles = ", ".join(preferences.target_roles[:6])
    places = "; ".join(
        f"{', '.join(place.cities)}, {place.country}" if place.cities else place.country
        for place in preferences.locations[:6]
    )
    age = f"Posted in the last {preferences.posted_within_days} days."
    countries = {fold_country(place.country) for place in preferences.locations}
    boards = (
        "job boards for the Gulf, such as GulfTalent and Naukrigulf"
        if countries & GULF
        else "job boards that are popular in that country, other than LinkedIn and Indeed"
    )
    return [
        f"{roles}, and other names for the same work, in {places}. {age}",
        f"{roles} at local employers in {places}, on the employers' own career pages. {age}",
        f"{roles} in {places}, on {boards}. {age}",
    ]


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
    known = dict.fromkeys(job.canonical_url for job in (*employers.jobs, *boards.jobs))
    summary = {
        "headline": payload.profile.headline,
        "summary": [fact.text for fact in payload.profile.summary_facts],
        "skills": [skill.name for skill in payload.profile.skills],
    }
    jobs: dict[str, CandidateJob] = {}
    problem: str | None = None
    briefs = research_briefs(payload.preferences) if context.config.sources.web_research else []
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
                known_urls=list(known)[:KNOWN_URLS],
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
    context.count(found=context.checkpoint.state.counts.found + len(results.jobs))

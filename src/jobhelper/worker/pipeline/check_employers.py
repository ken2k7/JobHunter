"""Stage 3: read the career sites of Dad's employers (SPEC.md Section 11.3)."""

from __future__ import annotations

from pydantic import Field

from jobhelper.shared.answers import PlannedSearch
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    CandidateJob,
    Contract,
    Employer,
    EmployerCheck,
    Preferences,
)
from jobhelper.worker.context import SEARCH_SHARE, Context, run_all
from jobhelper.worker.pipeline.plan_searches import batch_payload
from jobhelper.worker.pipeline.text import fold
from jobhelper.worker.services import Services
from jobhelper.worker.sources.ats import all_adapters
from jobhelper.worker.sources.ats.base import (
    AdapterError,
    AdapterMatch,
    CareerSiteAdapter,
    JobQuery,
)
from jobhelper.worker.sources.web import MANUAL_CHECK_CODES, FetchError, open_page

HOSTS_AT_ONCE = 8
GENERIC = "generic"
SYSTEM_NAMES = {
    "smartrecruiters": "SmartRecruiters",
    "workday": "Workday",
    "oracle": "Oracle Recruiting",
    "successfactors": "SAP SuccessFactors",
}


class EmployerResults(Contract):
    jobs: list[CandidateJob]
    checks: list[EmployerCheck]
    unfinished: list[str] = Field(default_factory=list)


class _ManualCheckError(Exception):
    """A person should look at this page."""


def job_query(
    employer: Employer, preferences: Preferences, searches: list[PlannedSearch]
) -> JobQuery:
    titles = dict.fromkeys([*preferences.target_roles, *(s.title for s in searches)])
    return JobQuery(
        company=employer.name,
        titles=tuple(titles),
        locations=preferences.locations,
        open_to_relocation=preferences.open_to_relocation,
    )


async def _detect(
    context: Context, employer: Employer, adapters: dict[str, CareerSiteAdapter]
) -> tuple[AdapterMatch, str | None]:
    """The adapter to use, and the name of a career system that is switched off."""
    services: Services = context.services
    page = await open_page(services.web, employer.careers_url or "")
    if page.status in {404, 410}:
        raise _ManualCheckError("The careers page was not found. Check its address.")
    if not page.ok:
        raise FetchError("server_error", str(page.status))
    switched_off = None
    for name, adapter in adapters.items():
        match = adapter.detect(page.final_url, page.text) if name != GENERIC else None
        if match and context.config.adapters.get(name, False):
            return match, None
        if match:
            switched_off = switched_off or name
    return AdapterMatch(GENERIC, {"url": page.final_url}), switched_off


async def _read_jobs(
    context: Context,
    employer: Employer,
    adapters: dict[str, CareerSiteAdapter],
    query: JobQuery,
) -> tuple[list[CandidateJob], AdapterMatch]:
    saved = employer.adapter
    if saved in adapters and saved != GENERIC and context.config.adapters.get(saved, False):
        try:
            jobs = await adapters[saved].list_jobs(employer.adapter_config, query)
        except AdapterError:
            log_event("saved_adapter_failed", employer_id=employer.id, adapter=saved)
        else:
            return jobs, AdapterMatch(saved, employer.adapter_config)
    match, switched_off = await _detect(context, employer, adapters)
    if match.adapter == GENERIC and not context.config.adapters.get(GENERIC, False):
        raise _ManualCheckError("This page cannot be read automatically.")
    jobs = await adapters[match.adapter].list_jobs(match.config, query)
    if not jobs and switched_off:
        name = SYSTEM_NAMES.get(switched_off, switched_off)
        raise _ManualCheckError(f"This site uses {name}, which cannot be read yet.")
    return jobs, match


async def _check_one(
    context: Context,
    employer: Employer,
    adapters: dict[str, CareerSiteAdapter],
    query: JobQuery,
    results: EmployerResults,
) -> None:
    check = EmployerCheck(employer_id=employer.id, checked_at=context.clock(), result="ok")
    try:
        jobs, match = await _read_jobs(context, employer, adapters, query)
    except _ManualCheckError as error:
        check.result, check.detail = "needs_manual_check", str(error)
    except FetchError as error:
        manual = error.code in MANUAL_CHECK_CODES
        check.result = "needs_manual_check" if manual else "failed"
        check.detail = (
            "This website does not allow automatic checks." if manual else "It did not answer."
        )
    except AdapterError as error:
        check.result, check.detail = "needs_manual_check", str(error)
    else:
        check.result = "ok" if jobs else "no_jobs"
        check.jobs_found = len(jobs)
        check.adapter = match.adapter
        # A plain page is detected again each time, in case the company changes its system.
        check.adapter_config = match.config if match.adapter != GENERIC else {}
        results.jobs.extend(jobs)
    results.checks.append(check)
    log_event("employer_checked", employer_id=employer.id, result=check.result)


async def check_employers(context: Context) -> None:
    payload = batch_payload(context)
    services: Services = context.services
    results = EmployerResults(jobs=[], checks=[])
    adapters = {adapter.name: adapter for adapter in all_adapters(services.web)}
    searches = context.checkpoint.load("plan_searches", list[PlannedSearch])
    avoided = {fold(name) for name in payload.preferences.avoid_companies}
    work, waiting = [], []
    for employer in payload.employers:
        if not employer.enabled or not context.config.sources.employers:
            continue
        if employer.careers_url is None or fold(employer.name) in avoided:
            detail = "It has no careers page address." if employer.careers_url is None else ""
            results.checks.append(
                EmployerCheck(
                    employer_id=employer.id,
                    checked_at=context.clock(),
                    result="skipped",
                    detail=detail,
                )
            )
            continue
        query = job_query(employer, payload.preferences, searches)
        waiting.append(employer.id)
        work.append(_check_one(context, employer, adapters, query, results))
    if not await run_all(context, work, at_once=HOSTS_AT_ONCE, share=SEARCH_SHARE):
        done = {check.employer_id for check in results.checks}
        results.unfinished = [name for name in waiting if name not in done]
        context.mark_incomplete("There wasn't enough time to check every company website.")
    # Finishing order depends on the network. A fixed order keeps results repeatable.
    results.jobs.sort(key=lambda job: job.canonical_url)
    results.checks.sort(key=lambda check: check.employer_id)
    context.checkpoint.save("check_employers", EmployerResults, results)
    context.count(found=context.checkpoint.state.counts.found + len(results.jobs))

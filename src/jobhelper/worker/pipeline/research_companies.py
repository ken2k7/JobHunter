"""Stage 8: short notes about each company and position (SPEC.md Section 11.8)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from jobhelper.shared.answers import CompanyBriefAnswer
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import Contract, JobNotes, SourceLink, UtcTime
from jobhelper.shared.paths import write_atomic
from jobhelper.worker.context import Context, LimitReachedError, raise_unless_recoverable
from jobhelper.worker.pipeline.clean_results import normal_company
from jobhelper.worker.pipeline.score_jobs import ScoredResults, posting_data
from jobhelper.worker.pipeline.text import clean_text
from jobhelper.worker.services import Services
from jobhelper.worker.sources.web import FetchError

REUSE_FOR = timedelta(days=30)
SOURCES = 3
NOT_FOUND = "I couldn't find reliable information about this company."
NOT_FOUND_WARNING = "Be careful: I couldn't find reliable information about this company."
NO_COMPANY_NOTES = "Notes about this company are not ready."
NO_POSITION_NOTES = "Read the job posting to see the daily work."


class CompanyNotes(Contract):
    company: str
    text: str
    sources: list[SourceLink]
    researched_at: UtcTime


class ResearchResults(Contract):
    """Notes in the same order as the scored jobs."""

    notes: list[JobNotes]


class NotesStore:
    """Company notes for 30 days. They hold public facts only, nothing about Dad."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self.recent: dict[str, CompanyNotes] = {}

    def _path(self, company: str) -> Path | None:
        name = hashlib.sha256(normal_company(company).encode()).hexdigest()[:32]
        return self.folder / f"{name}.json" if self.folder else None

    def load(self, company: str, now: datetime) -> CompanyNotes | None:
        key = normal_company(company)
        if not key:
            return None
        notes = self.recent.get(key)
        path = self._path(company)
        if notes is None and path is not None:
            try:
                notes = CompanyNotes.model_validate_json(path.read_bytes())
            except (OSError, ValidationError):
                return None
        return notes if notes and now - notes.researched_at < REUSE_FOR else None

    def save(self, notes: CompanyNotes) -> None:
        key = normal_company(notes.company)
        path = self._path(notes.company)
        if not key:
            return
        self.recent[key] = notes
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                write_atomic(path, notes.model_dump_json(indent=1).encode())
            except OSError as error:
                log_event("company_notes_failed", error=error)


async def working_sources(context: Context, sources: list[SourceLink]) -> list[SourceLink]:
    """The AI can invent an address. Keep only pages that exist."""
    services: Services = context.services
    kept = []
    for source in sources[:SOURCES]:
        context.cancel.raise_if_cancelled()
        try:
            page = await services.web.get(source.url)
        except FetchError as error:
            # A website that refuses automatic visitors still exists.
            exists = error.code in {"blocked", "not_allowed", "too_large", "not_text"}
        else:
            exists = page.ok
        if exists:
            kept.append(source)
    return kept


async def research_companies(context: Context) -> None:
    services: Services = context.services
    scored = context.checkpoint.load("score_jobs", ScoredResults)
    store = NotesStore(services.company_folder)
    results: list[JobNotes] = []
    for found in scored.jobs:
        job = found.item.job
        known = store.load(job.company, context.clock())
        notes = JobNotes(
            company=known.text if known else NO_COMPANY_NOTES,
            position=NO_POSITION_NOTES,
            sources=known.sources if known else [],
        )
        if context.ai_allowed:
            try:
                # Known companies need no new web search, only a note about this position.
                answer = await context.ask(
                    "company_brief",
                    CompanyBriefAnswer,
                    allow_web=known is None,
                    posting=posting_data(job),
                )
            except EngineError as error:
                raise_unless_recoverable(error)
                context.mark_incomplete("Some company notes are missing.")
            except LimitReachedError as error:
                context.limit_reached(error)
            else:
                notes.position = clean_text(answer.position, 1200) or NO_POSITION_NOTES
                if known is None:
                    known = await _keep(context, store, job.company, answer)
                    notes.company, notes.sources = known.text, known.sources
        if known is not None and not known.sources:
            found.fit.check_first = list(dict.fromkeys([NOT_FOUND_WARNING, *found.fit.check_first]))
        results.append(notes)
    context.checkpoint.save("research_companies", ResearchResults, ResearchResults(notes=results))
    # The warning about an unknown company belongs to the job's list of things to check.
    context.checkpoint.save("score_jobs", ScoredResults, scored)


async def _keep(
    context: Context, store: NotesStore, company: str, answer: CompanyBriefAnswer
) -> CompanyNotes:
    sources = await working_sources(context, answer.sources)
    text = clean_text(answer.company, 1200)
    notes = CompanyNotes(
        company=company,
        text=text if sources and text else NOT_FOUND,
        sources=sources,
        researched_at=context.clock(),
    )
    if sources:
        store.save(notes)
    return notes

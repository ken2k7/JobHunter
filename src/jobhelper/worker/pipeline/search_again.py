"""Stage 8: search again when there are too few good matches (SPEC.md Section 11.11).

Another round uses the same stages as the first one, with other titles and other places to look. It
has its own files, its own part of the time and its own AI calls, so it can never use up what the
resumes need. A round that fails is left out, and everything found before it stays.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace

from jobhelper.shared.answers import MorePlanAnswer, PlannedSearch
from jobhelper.shared.config import WorkerConfig
from jobhelper.shared.engines.base import EngineError
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    BatchPayload,
    Contract,
    KnownJob,
    Preferences,
    ProgressCounts,
    SourceFailure,
    fit_label,
)
from jobhelper.worker.checkpoint import Checkpoint
from jobhelper.worker.context import (
    Context,
    ExtraRound,
    LimitReachedError,
    raise_unless_recoverable,
)
from jobhelper.worker.pipeline.check_employers import EmployerResults
from jobhelper.worker.pipeline.clean_results import (
    CleanJob,
    CleanResults,
    clean_results,
    group_repeats,
)
from jobhelper.worker.pipeline.plan_searches import batch_payload, tidy_searches
from jobhelper.worker.pipeline.score_jobs import (
    ScoredResults,
    Scores,
    calls_for_resumes,
    choose,
    compare,
    good_ones,
    total,
)
from jobhelper.worker.pipeline.search_boards import SourceResults, search_boards
from jobhelper.worker.pipeline.text import clean_text, fold, fold_country
from jobhelper.worker.pipeline.verify_postings import (
    VerifiedResults,
    is_open,
    verify_postings,
)
from jobhelper.worker.pipeline.web_research import BRIEFS, web_research

ROUNDS = ("round_2", "round_3")
GOAL = 0.6  # This part of the jobs that Dad wants should be strong or good matches.
FEWEST_CALLS = 8
FEWEST_SECONDS = 10 * 60
SEARCHES = 10
PLANNED_BRIEFS = 4
SHOWN_RESULTS = 40
SHOWN_UNREAD = 10
LONGEST_BRIEF = 600


class RoundTotals(Contract):
    """What all rounds did together, for the result file."""

    searches: list[str]
    failures: list[SourceFailure]  # Of the first round. The others are a bonus.
    removed: dict[str, int]


# --- The plan of a round ---


def _name(search: PlannedSearch) -> str:
    return f"{search.title} in {search.city or search.country}"


def _key(title: str, search: PlannedSearch) -> tuple[str, str, str]:
    return fold(title), fold(search.city), fold_country(search.country)


def _compared(earlier: list[Checkpoint]) -> list[dict[str, object]]:
    """The best results first. The AI learns from them what to look for and what to avoid."""
    rows: list[tuple[int, dict[str, object]]] = []
    for part in earlier:
        answers = {score.candidate_id: score for score in part.load("scores", Scores).answers}
        for item in part.load("verify_postings", VerifiedResults).jobs:
            score = answers.get(item.job.candidate_id)
            if score is None:
                continue
            points = total(score)
            row: dict[str, object] = {
                "title": item.job.title,
                "company": item.job.company,
                "location": item.job.location or "not stated",
                "points": points,
                "match": fit_label(points) or "no",
                "missing": score.gaps[:2],
            }
            rows.append((points, row))
    rows.sort(key=lambda row: -row[0])
    if len(rows) > SHOWN_RESULTS:  # The best and the worst say the most.
        rows = [*rows[: SHOWN_RESULTS - 10], *rows[-10:]]
    return [row for _, row in rows]


def _unread_brief(earlier: list[Checkpoint]) -> list[str]:
    """Some boards show a job but not its text. Its own page often is on another website."""
    unread = earlier[-1].load("verify_postings", VerifiedResults).unread
    names = dict.fromkeys(
        f"{item.job.title} at {item.job.company}"
        + (f" in {item.job.location}" if item.job.location else "")
        for item in unread
    )
    if not names:
        return []
    return [
        "Find the page of each of these openings on the employer's own website or on another "
        f"website that shows the full text: {'; '.join(list(names)[:SHOWN_UNREAD])}. Return a page "
        "only if it is about the same job."
    ]


def _without_ai(planned: list[PlannedSearch]) -> list[PlannedSearch]:
    """The other names for the same work, which the first round did not search for."""
    return [
        search.model_copy(update={"title": title, "alternative_titles": []})
        for search in planned
        for title in search.alternative_titles
    ]


async def plan_more(context: Context) -> None:
    if context.extra is None:
        raise TypeError("Only another round of searching has this step")
    payload, earlier = context.extra.payload, context.extra.earlier
    planned = [
        search for part in earlier for search in part.load("plan_searches", list[PlannedSearch])
    ]
    briefs_done = [
        brief for part in earlier for brief in part.load("web_research", SourceResults).searches
    ]
    searches, briefs = _without_ai(planned), []
    try:
        answer = await context.ask(
            "plan_more",
            MorePlanAnswer,
            instructions=payload.instructions,
            profile=payload.profile,
            preferences=payload.preferences,
            results=_compared(earlier),
            done=[*map(_name, planned), *briefs_done],
        )
        searches = answer.searches
        briefs = [clean_text(brief, LONGEST_BRIEF) for brief in answer.briefs[:PLANNED_BRIEFS]]
    except EngineError as error:
        raise_unless_recoverable(error)
    done = {_key(search.title, search) for search in planned}
    new = [search for search in searches if _key(search.title, search) not in done]
    # Half of the calls stay for comparing what is found.
    briefs = [*_unread_brief(earlier), *filter(None, briefs)][: max(context.calls_left // 2, 1)]
    checkpoint = context.checkpoint
    checkpoint.save(BRIEFS, list[str], briefs)
    # The company websites were read in the first round. They would show the same jobs again.
    checkpoint.save("check_employers", EmployerResults, EmployerResults(jobs=[], checks=[]))
    tidy = tidy_searches(new, payload.preferences)[:SEARCHES]
    checkpoint.save("plan_searches", list[PlannedSearch], tidy)


async def compare_new(context: Context) -> None:
    items = context.checkpoint.load("verify_postings", VerifiedResults).jobs
    context.checkpoint.save("scores", Scores, await compare(context, items))


Step = tuple[str, Callable[[Context], Awaitable[None]]]
STEPS: tuple[Step, ...] = (
    ("plan_more", plan_more),
    ("search_boards", search_boards),
    ("web_research", web_research),
    ("clean_results", clean_results),
    ("verify_postings", verify_postings),
    ("scores", compare_new),
)


# --- All rounds together ---


def finished_rounds(checkpoint: Checkpoint) -> list[Checkpoint]:
    parts = [checkpoint.part(name) for name in ROUNDS]
    return [checkpoint, *(part for part in parts if part.is_done(STEPS[-1][0]))]


def round_totals(checkpoint: Checkpoint) -> RoundTotals:
    rounds = finished_rounds(checkpoint)
    sources = ("search_boards", "web_research")
    first, *others = [[part.load(name, SourceResults) for name in sources] for part in rounds]
    searched = [*first, *(done for more in others for done in more)]
    removed: Counter[str] = Counter()
    for part in rounds:
        removed.update(part.load("clean_results", CleanResults).removed)
        removed.update(part.load("verify_postings", VerifiedResults).removed)
    removed.update(checkpoint.load("score_jobs", ScoredResults).removed)
    return RoundTotals(
        searches=list(dict.fromkeys(name for done in searched for name in done.searches)),
        failures=[failure for done in first for failure in done.failures],
        removed=dict(removed),
    )


def _counts(rounds: list[Checkpoint]) -> ProgressCounts:
    found = unique = opened = 0
    for part in rounds:
        found += len(part.load("check_employers", EmployerResults).jobs)
        found += len(part.load("search_boards", SourceResults).jobs)
        found += len(part.load("web_research", SourceResults).jobs)
        unique += len(part.load("clean_results", CleanResults).jobs)
        opened += sum(is_open(i.job) for i in part.load("verify_postings", VerifiedResults).jobs)
    return ProgressCounts(found=found, unique=unique, open=opened)


def _choose(payload: BatchPayload, rounds: list[Checkpoint]) -> ScoredResults:
    """The best jobs of all rounds, chosen as if they had been found together."""
    items: dict[int, CleanJob] = {}
    scores = Scores(answers=[], not_compared=[])
    for part in rounds:
        found = part.load("scores", Scores)
        scores.answers += found.answers
        scores.not_compared += found.not_compared
        items |= {id(i.job): i for i in part.load("verify_postings", VerifiedResults).jobs}
    different: list[CleanJob] = []
    compared = {score.candidate_id for score in scores.answers}
    for group in group_repeats([i.job for i in items.values()], payload.preferences.locations):
        group.sort(key=lambda job: (job.candidate_id not in compared, not is_open(job)))
        different.append(items[id(group[0])])
    results = choose(different, scores, payload.preferences, set(payload.profile.iter_ids()))
    if repeats := len(items) - len(different):
        results.removed["duplicate"] = results.removed.get("duplicate", 0) + repeats
    return results


def goal(preferences: Preferences) -> int:
    return math.ceil(GOAL * preferences.batch_size)


# --- One more round ---


def _known(payload: BatchPayload, earlier: list[Checkpoint]) -> list[KnownJob]:
    """Jobs of the earlier rounds, except those that nobody could read yet."""
    known = {job.canonical_url: job for job in payload.known_jobs}
    for part in earlier:
        verified = part.load("verify_postings", VerifiedResults)
        unread = {item.job.canonical_url for item in verified.unread}
        for item in (*part.load("clean_results", CleanResults).jobs, *verified.jobs):
            if item.job.canonical_url in unread:
                continue
            for url in (item.job.canonical_url, *item.other_urls):
                known[url] = KnownJob(fingerprint=item.fingerprint, canonical_url=url)
    return list(known.values())


def _without_stopped(config: WorkerConfig, earlier: list[Checkpoint]) -> WorkerConfig:
    """A board that refused in an earlier round is left alone for the rest of this batch."""
    stopped = {
        board for part in earlier for board in part.load("search_boards", SourceResults).stopped
    }
    boards = {name: on and name not in stopped for name, on in config.boards.items()}
    return config.model_copy(update={"boards": boards})


async def _one_round(context: Context, part: Checkpoint, earlier: list[Checkpoint]) -> bool:
    """``False`` when the round could not finish. Then nothing of it is used."""
    payload = batch_payload(context)
    context.save()  # The round goes on counting from this moment.
    extra = replace(
        context,
        checkpoint=part,
        config=_without_stopped(context.config, earlier),
        extra=ExtraRound(
            payload=payload.model_copy(update={"known_jobs": _known(payload, earlier)}),
            earlier=earlier,
            starts_at=context.elapsed_seconds,
            keep_calls=calls_for_resumes(context),
            counts_before=_counts(earlier),
        ),
    )
    try:
        for name, step in STEPS:
            if not part.is_done(name):
                await step(extra)
                part.done(name)
                context.save()
    except (EngineError, LimitReachedError) as error:
        if isinstance(error, EngineError):
            raise_unless_recoverable(error)
        log_event("extra_round_ended", kind=str(error))
        return False
    return True


def _has_room(context: Context) -> bool:
    calls = context.calls_left - calls_for_resumes(context)
    enough_time = context.seconds_until(1) >= FEWEST_SECONDS
    return context.ai_allowed and calls >= FEWEST_CALLS and enough_time


async def search_again(context: Context) -> None:
    checkpoint = context.checkpoint
    if not checkpoint.has("scores"):
        return  # An older version of the program chose these jobs.
    payload = batch_payload(context)
    rounds = finished_rounds(checkpoint)
    results = checkpoint.load("score_jobs", ScoredResults)
    if len(rounds) > 1:  # The laptop was off in between.
        results = _choose(payload, rounds)
    for name in ROUNDS:
        part = checkpoint.part(name)
        begun = part.is_done(STEPS[0][0])
        good = good_ones(results.jobs)
        if not begun and (good >= goal(payload.preferences) or not _has_room(context)):
            break
        log_event("extra_round", part=name, good=good)
        if not await _one_round(context, part, [r for r in rounds if r.prefix != part.prefix]):
            break
        rounds = finished_rounds(checkpoint)
        results = _choose(payload, rounds)
        if not part.load("verify_postings", VerifiedResults).jobs:
            break  # Nothing new was found, so searching once more would not help either.
    checkpoint.save("score_jobs", ScoredResults, results)
    counts = _counts(rounds)
    context.count(
        found=counts.found, unique=counts.unique, open=counts.open, selected=len(results.jobs)
    )

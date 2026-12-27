"""Makes the worker that the settings ask for: its engine, its sources and its folder."""

from __future__ import annotations

from pathlib import Path

from jobhelper.shared.config import ConfigError, WorkerConfig
from jobhelper.shared.engines.base import AIEngine
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.exchange import WorkerExchange
from jobhelper.shared.paths import WorkerFolders
from jobhelper.shared.spending import Limits, SpendGuard
from jobhelper.worker.keys import read_gemini_key
from jobhelper.worker.pipeline.package import BATCH_PLAN
from jobhelper.worker.pipeline.simple_requests import EMPLOYER_PLAN, PROFILE_PLAN
from jobhelper.worker.runner import Worker
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import JobSpyBoards
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from jobhelper.worker.usage import UsageFile
from jobhelper.worker.verify.browser import installed_browser
from jobhelper.worker.verify.fetch import SafeFetcher


def make_engine(config: WorkerConfig, folders: WorkerFolders) -> AIEngine:
    if config.engine.name == "mock":
        return MockEngine(config.engine.scenario)
    if config.engine.name == "claude":
        return _claude(config, folders)
    if config.engine.name == "codex":
        return _codex(config, folders)
    return _gemini(config, folders)


def _claude(config: WorkerConfig, folders: WorkerFolders) -> AIEngine:
    from jobhelper.shared.engines.claude import ClaudeCode, ClaudeEngine

    program = ClaudeCode(folders.claude_empty)
    return ClaudeEngine(program, model=config.engine.model, effort=config.engine.effort)


def _codex(config: WorkerConfig, folders: WorkerFolders) -> AIEngine:
    from jobhelper.shared.engines.codex import CodexEngine

    folders.codex_empty.mkdir(parents=True, exist_ok=True)
    return CodexEngine(folders.codex_empty, model=config.engine.model, effort=config.engine.effort)


def _gemini(config: WorkerConfig, folders: WorkerFolders) -> AIEngine:
    """Costs money, so it needs a key and a limit above 0 (Section 12.5)."""
    from jobhelper.shared.engines.gemini import GeminiEngine

    if config.gemini.stop_qar <= 0:
        raise ConfigError("Gemini has a limit of 0 QAR. Set a limit first, or choose another AI.")
    key = read_gemini_key()
    if not key:
        raise ConfigError("Save a Gemini key first, or choose another AI.")
    # engine.model can still hold the name of another model.
    chosen = config.engine.model
    model = chosen if chosen in config.gemini.prices else config.gemini.chat_model
    limits = Limits(stop_qar=config.gemini.stop_qar, is_free=False)
    guard = SpendGuard(UsageFile(folders.root / "usage.json"), config.gemini, lambda: limits)
    return GeminiEngine(key, model, guard)


def make_services(config: WorkerConfig, folders: WorkerFolders) -> Services:
    """The mock engine never opens a real website. It gets the fictional postings."""
    if config.engine.name == "mock":
        data = SampleData()
        return Services(boards=SampleBoards(data), web=SampleWeb(data), board_pause=lambda: 0)
    return Services(
        boards=JobSpyBoards(),
        web=SafeFetcher(folders.cache, browser=installed_browser()),
        company_folder=folders.cache / "companies",
    )


def make_worker(config: WorkerConfig, folders: WorkerFolders) -> Worker:
    if config.exchange_folder:
        root = Path(config.exchange_folder)
    elif config.engine.name == "mock":
        root = folders.root / "sample-exchange"  # Lets the mock run without any setup.
        root.mkdir(parents=True, exist_ok=True)
    else:
        raise ConfigError("Choose the shared folder first.")
    return Worker(
        exchange=WorkerExchange(root),
        folders=folders,
        config=config,
        engine=make_engine(config, folders),
        plans={"batch": BATCH_PLAN, "profile": PROFILE_PLAN, "employer_list": EMPLOYER_PLAN},
        services=make_services(config, folders),
    )


async def answer_waiting_requests(worker: Worker) -> None:
    worker.exchange.set_up()
    await worker.beat()
    while await worker.run_next():
        pass
    await worker.beat()


async def run_worker(worker: Worker, *, once: bool) -> None:
    try:
        await (answer_waiting_requests(worker) if once else worker.run_forever())
    finally:
        web = getattr(worker.services, "web", None)
        if isinstance(web, SafeFetcher):
            await web.close()

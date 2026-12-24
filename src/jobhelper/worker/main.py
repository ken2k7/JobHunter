"""Entry point for the worker on the Helper's laptop."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from jobhelper import __version__
from jobhelper.shared.config import ConfigError, WorkerConfig, load_worker_config
from jobhelper.shared.engines.base import AIEngine
from jobhelper.shared.engines.mock import SCENARIOS, MockEngine
from jobhelper.shared.exchange import ExchangeError, WorkerExchange
from jobhelper.shared.logging import configure_logging, log_event
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.pipeline.package import BATCH_PLAN
from jobhelper.worker.pipeline.simple_requests import EMPLOYER_PLAN, PROFILE_PLAN
from jobhelper.worker.runner import Worker
from jobhelper.worker.sample_batch import describe_result, send_sample_batch
from jobhelper.worker.services import Services
from jobhelper.worker.sources.boards import JobSpyBoards
from jobhelper.worker.sources.sample import SampleBoards, SampleData, SampleWeb
from jobhelper.worker.verify.browser import EdgeBrowser
from jobhelper.worker.verify.fetch import SafeFetcher


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhelper-worker", description="Job Helper Worker")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--engine", choices=["mock"], help="AI engine for this run")
    parser.add_argument("--scenario", choices=SCENARIOS, help="what the mock engine pretends")
    parser.add_argument("--exchange", type=Path, help="shared folder for this run")
    parser.add_argument("--data", type=Path, help="folder for worker files, for development")
    parser.add_argument("--once", action="store_true", help="answer waiting requests, then stop")
    parser.add_argument(
        "--sample-batch",
        action="store_true",
        help="run one search for the fictional sample person with the mock engine, then stop",
    )
    return parser


def make_engine(config: WorkerConfig) -> AIEngine:
    if config.engine.name == "mock":
        return MockEngine(config.engine.scenario)
    raise ConfigError(f"The {config.engine.name} engine is not part of this version yet.")


def make_services(config: WorkerConfig, folders: WorkerFolders) -> Services:
    """The mock engine never opens a real website. It gets the fictional postings."""
    if config.engine.name == "mock":
        data = SampleData()
        return Services(boards=SampleBoards(data), web=SampleWeb(data), board_pause=lambda: 0)
    return Services(
        boards=JobSpyBoards(),
        web=SafeFetcher(folders.cache, browser=EdgeBrowser()),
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
        engine=make_engine(config),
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
        web = worker.services.web
        if isinstance(web, SafeFetcher):
            await web.close()


def run_sample_batch(worker: Worker) -> int:
    if not isinstance(worker.engine, MockEngine):
        raise ConfigError("The sample search only works with --engine mock.")
    worker.exchange.set_up()
    request_id = send_sample_batch(worker.exchange.root)
    asyncio.run(run_worker(worker, once=True))
    sys.stdout.write(describe_result(worker.exchange.root, request_id) + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    folders = WorkerFolders(options.data) if options.data else WorkerFolders.default()
    engine: dict[str, Any] = {}
    if options.engine:
        engine["name"] = options.engine
    if options.scenario:
        engine["scenario"] = options.scenario
    changes: dict[str, Any] = {"engine": engine} if engine else {}
    if options.sample_batch:
        changes["limits"] = {"batches_per_day": 20}
    if options.exchange:
        changes["exchange_folder"] = str(options.exchange)
    try:
        configure_logging(folders.logs, "worker.log")
        worker = make_worker(load_worker_config(folders.config, changes), folders)
        log_event("worker_started", version=__version__, engine=worker.engine.name)
        if options.sample_batch:
            return run_sample_batch(worker)
        asyncio.run(run_worker(worker, once=options.once))
    except (ConfigError, ExchangeError) as error:
        sys.stderr.write(f"{error}\n")
        return 2
    except KeyboardInterrupt:
        log_event("worker_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

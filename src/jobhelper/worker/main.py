"""Entry point for the worker on the Helper's laptop."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import io
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from jobhelper import __version__
from jobhelper.shared.checks import all_right, report
from jobhelper.shared.config import ConfigError, load_worker_config
from jobhelper.shared.engines.mock import SCENARIOS, MockEngine
from jobhelper.shared.exchange import ExchangeError
from jobhelper.shared.logging import configure_logging, log_event
from jobhelper.shared.paths import WorkerFolders
from jobhelper.shared.running import has_terminal, mark_running

# Standalone mode of Dad's app and the tests take these from here.
from jobhelper.worker.build import make_services as make_services
from jobhelper.worker.build import make_worker as make_worker
from jobhelper.worker.build import run_worker as run_worker
from jobhelper.worker.checks import run_checks
from jobhelper.worker.instance import Instance
from jobhelper.worker.runner import Worker
from jobhelper.worker.sample_batch import describe_result, send_sample_batch
from jobhelper.worker.settings import join_app
from jobhelper.worker.startup import HIDDEN

ALREADY_OPEN = "Job Helper Worker is already open on this computer."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhelper-worker", description="Job Helper Worker")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["doctor"],
        help="doctor: check the setup, say how to fix each problem, then stop",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--engine", choices=["mock", "claude", "codex", "gemini"], help="AI engine for this run"
    )
    parser.add_argument("--scenario", choices=SCENARIOS, help="what the mock engine pretends")
    parser.add_argument("--exchange", type=Path, help="shared folder for this run")
    parser.add_argument("--data", type=Path, help="folder for worker files, for development")
    parser.add_argument("--no-window", action="store_true", help="work in the terminal")
    parser.add_argument(
        HIDDEN, action="store_true", help="start with only the icon beside the clock (Windows)"
    )
    parser.add_argument(
        "--beside-app", type=Path, metavar="FOLDER", help="work for the app on this laptop"
    )
    parser.add_argument("--quit", action="store_true", help="stop the worker that is open")
    parser.add_argument("--once", action="store_true", help="answer waiting requests, then stop")
    parser.add_argument(
        "--sample-batch",
        action="store_true",
        help="run one search for the fictional sample person with the mock engine, then stop",
    )
    return parser


def tell(text: str) -> None:
    """The installed program has no terminal, so Windows shows a message box."""
    if sys.platform == "win32" and not has_terminal():
        ctypes.windll.user32.MessageBoxW(None, text, "Job Helper Worker", 0x40)
    else:
        sys.stderr.write(f"{text}\n")


def run_sample_batch(worker: Worker) -> int:
    if not isinstance(worker.engine, MockEngine):
        raise ConfigError("The sample search only works with --engine mock.")
    worker.exchange.set_up()
    request_id = send_sample_batch(worker.exchange.root)
    asyncio.run(run_worker(worker, once=True))
    sys.stdout.write(describe_result(worker.exchange.root, request_id) + "\n")
    return 0


def run_doctor(folders: WorkerFolders, changes: dict[str, Any]) -> int:
    checks = asyncio.run(run_checks(load_worker_config(folders.config, changes), folders))
    if sys.stdout is None:
        tell(report(checks))
    else:
        if isinstance(sys.stdout, io.TextIOWrapper):  # A folder name can have any letters.
            sys.stdout.reconfigure(errors="replace")
        sys.stdout.write(f"{report(checks)}\n")
    return 0 if all_right(checks) else 1


def run_in_terminal(
    options: argparse.Namespace, folders: WorkerFolders, changes: dict[str, Any]
) -> int:
    worker = make_worker(load_worker_config(folders.config, changes), folders)
    log_event("worker_started", version=__version__, engine=worker.engine.name)
    if options.sample_batch:
        return run_sample_batch(worker)
    asyncio.run(run_worker(worker, once=options.once))
    return 0


def run_window(
    options: argparse.Namespace,
    folders: WorkerFolders,
    changes: dict[str, Any],
    instance: Instance,
) -> int:
    # Loaded only here, because the terminal modes need no window.
    from jobhelper.worker.service import WorkerService
    from jobhelper.worker.window.desktop import WindowError, WorkerWindow

    service = WorkerService(folders, changes)
    try:
        window = WorkerWindow(service, instance, hidden=options.hidden)
        service.start()
        log_event("worker_started", version=__version__, engine=service.config.engine.name)
        window.run()
    except WindowError as error:
        tell(str(error))
        return 2
    finally:
        service.stop()
    return 0


def read_changes(options: argparse.Namespace) -> dict[str, Any]:
    """Command-line options count for this run only."""
    engine = {"name": options.engine, "scenario": options.scenario}
    changes: dict[str, Any] = {"engine": {k: v for k, v in engine.items() if v}}
    if options.sample_batch:
        changes["limits"] = {"batches_per_day": 20}
    if options.exchange:
        changes["exchange_folder"] = str(options.exchange)
    return {name: value for name, value in changes.items() if value}


def main(argv: Sequence[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    folders = WorkerFolders(options.data) if options.data else WorkerFolders.default()
    changes = read_changes(options)
    in_terminal = options.no_window or options.once or options.sample_batch
    mark_running("JobHelperWorkerIsOpen")
    instance = Instance(folders.root)
    try:
        configure_logging(folders.logs, "worker.log")
        if options.command == "doctor":
            return run_doctor(folders, changes)
        if options.quit:
            return 0 if instance.stop_first() else 1
        if not instance.acquire():
            if in_terminal or not (options.hidden or instance.show_first()):
                tell(ALREADY_OPEN)
                return 1
            return 0
        if options.beside_app:
            join_app(folders.config, options.beside_app)
        if in_terminal:
            return run_in_terminal(options, folders, changes)
        return run_window(options, folders, changes, instance)
    except (ConfigError, ExchangeError) as error:
        tell(str(error))
        return 2
    except KeyboardInterrupt:
        log_event("worker_stopped")
        return 0
    finally:
        instance.release()


if __name__ == "__main__":
    raise SystemExit(main())

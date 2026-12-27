"""Entry point for Dad's app: one copy, its server, its window and, if asked, a worker."""

from __future__ import annotations

import argparse
import io
import sqlite3
import sys
import threading
from collections.abc import Sequence
from contextlib import suppress
from datetime import date
from pathlib import Path
from typing import Protocol

from jobhelper import __version__
from jobhelper.app.checks import run_checks
from jobhelper.app.companion import Companion, worker_command
from jobhelper.app.db.connection import is_disk_full
from jobhelper.app.db.store import Database
from jobhelper.app.instance import Instance, is_link, job_from_link
from jobhelper.app.poller import Poller, Repeater
from jobhelper.app.recovery import StartError, full_disk_text, open_records
from jobhelper.app.server import LocalServer
from jobhelper.app.services import claude, updates
from jobhelper.app.services.excel import LOOK_SECONDS
from jobhelper.app.standalone import LocalWorker
from jobhelper.app.state import AppState
from jobhelper.app.tour import OPTION, fill_tour
from jobhelper.app.windows import DesktopWindow, WindowError, ask_yes_no, show_message
from jobhelper.shared.checks import all_right, report
from jobhelper.shared.config import ConfigError, load_app_config
from jobhelper.shared.logging import (
    close_logging,
    configure_logging,
    log_event,
    set_private_details,
)
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import AppFolders
from jobhelper.shared.running import mark_running


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhelper", description="Job Helper")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["doctor"],
        help="doctor: check the setup, say how to fix each problem, then stop",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--mode", choices=["dad", "standalone"], default="dad")
    parser.add_argument("--engine", choices=["mock"], help="AI engine for standalone mode")
    parser.add_argument("--scenario", help="what the mock engine pretends")
    parser.add_argument(
        "--one-laptop", action="store_true", help="start the worker on this laptop, too"
    )
    parser.add_argument("--data", type=Path, help="folder for all files, for development")
    parser.add_argument(OPTION, action="store_true", help="show sample jobs, without searching")
    parser.add_argument("--open-job", type=int, help="show this job")
    parser.add_argument(
        "--no-window", action="store_true", help="print the address for a browser instead"
    )
    return parser


def read_options(argv: Sequence[str]) -> argparse.Namespace:
    """A link can come from any website, so nothing beside it is read."""
    link = next((text for text in argv if is_link(text)), None)
    if link is None:
        return build_parser().parse_args(argv)
    options = build_parser().parse_args([])
    options.open_job = job_from_link(link)
    return options


def choose_folders(data: Path | None, *, sample: bool, tour: bool = False) -> AppFolders:
    """Sample data never mixes with Dad's real records or files."""
    folders = AppFolders.default()
    if data is None and sample:
        data = folders.data_root.with_name("JobHelperTour" if tour else "JobHelperSample")
    if data is not None:
        return AppFolders(data / "app", data / "files")
    config = load_app_config(folders.config)
    if config.files_folder:
        return AppFolders(folders.data_root, Path(config.files_folder))
    return folders


def make_daily_backup(db: Database, today: date) -> None:
    """A full disk or a missing folder must not keep Dad away from his jobs."""
    try:
        db.daily_backup(today)
    except (OSError, sqlite3.Error) as error:
        log_event("backup_failed", error=error)


class LastStep(Protocol):
    """What Dad chose and what can only happen when the app has closed its own files."""

    def run(self) -> str:
        """Returns the words for Dad, if there are any."""
        ...


def run_app(
    options: argparse.Namespace, folders: AppFolders, instance: Instance
) -> LastStep | None:
    """Returns what is left to do: delete everything, or install a new version."""
    sample = options.engine == "mock" or options.look_around
    db = open_records(folders, ask_yes_no)
    state: AppState | None = None
    worker: LocalWorker | None = None
    server: LocalServer | None = None
    poller: Poller | None = None
    excel: Repeater | None = None
    account: Repeater | None = None
    newer: Repeater | None = None
    try:
        make_daily_backup(db, utc_now().astimezone().date())
        standalone = options.mode == "standalone"
        beside = None if standalone or sample else worker_command(wanted=options.one_laptop)
        shared = folders.data_root / "exchange" if standalone or beside else None
        state = AppState(
            folders=folders,
            db=db,
            mode=options.mode,
            sample_data=sample,
            own_exchange=shared,
            gemini=load_app_config(folders.config).gemini,
        )
        if options.look_around:
            fill_tour(state)
        if beside and shared is not None:
            companion = Companion(beside, shared, options.data / "worker" if options.data else None)
            companion.start()
            account = Repeater("claude", claude.LOOK_SECONDS, state.work_with(companion).look)
            account.start()
            if updates.can_update():
                look = state.update_with(companion).look
                newer = Repeater("updates", updates.LOOK_SECONDS, look)
                newer.start()
        elif shared is not None:
            worker = LocalWorker(
                shared, folders.data_root / "worker", sample=sample, scenario=options.scenario
            )
            worker.start()
        set_private_details(state.contacts.read())
        poller = Poller(state)
        poller.start()
        excel = Repeater("excel", LOOK_SECONDS, state.tracker.look)
        excel.start()
        server = LocalServer(state)
        server.start()
        instance.announce(server.access.port, server.instance_token)
        log_event("app_started", version=__version__, mode=options.mode)
        path = "/" if options.open_job is None else f"/jobs/{options.open_job}"
        show(state, server.address(path), window=not options.no_window)
    finally:
        if server is not None:
            server.stop()
        if poller is not None:
            poller.stop()
        if account is not None and state is not None and state.claude is not None:
            state.claude.close()
            account.stop()
        if newer is not None and state is not None and state.updates is not None:
            state.updates.close()
            newer.stop()
        if excel is not None:
            excel.stop()
            if state is not None and state.wipe is None:
                state.tracker.finish()
        if worker is not None:
            worker.stop()
        db.close()
        log_event("app_stopped")
    return state.wipe or (state.updates.last_step if state.updates else None)


def show(state: AppState, address: str, *, window: bool) -> None:
    """Returns when the app should stop."""
    if not window:
        sys.stdout.write(f"{address}\n")
        sys.stdout.flush()
        closing = threading.Event()
        state.close_app = closing.set
        with suppress(KeyboardInterrupt):
            closing.wait()
        return
    desktop = DesktopWindow(address, state.settings.read().window)
    state.desktop = desktop
    state.close_app = desktop.close
    place = desktop.run()
    state.desktop = state.close_app = None
    if place is not None and state.wipe is None:
        state.settings.write(window=place.model_dump())


def run_doctor(folders: AppFolders) -> int:
    checks = run_checks(folders)
    if sys.stdout is None:  # An installed app has no terminal.
        show_message(report(checks))
    else:
        if isinstance(sys.stdout, io.TextIOWrapper):  # A folder name can have any letters.
            sys.stdout.reconfigure(errors="replace")
        sys.stdout.write(f"{report(checks)}\n")
    return 0 if all_right(checks) else 1


def main(argv: Sequence[str] | None = None) -> int:
    options = read_options(sys.argv[1:] if argv is None else argv)
    folders = AppFolders.default()
    try:
        if options.engine and options.mode != "standalone":
            raise ConfigError("Sample data needs --mode standalone.")
        if options.look_around and options.mode != "dad":
            raise ConfigError("--look-around does not search, so it needs no other mode.")
        folders = choose_folders(
            options.data,
            sample=options.engine == "mock" or options.look_around,
            tour=options.look_around,
        )
        configure_logging(folders.logs, "app.log")
        if options.command == "doctor":
            return run_doctor(folders)
        mark_running("JobHelperIsOpen")
        instance = Instance(folders.data_root)
        if not instance.acquire():
            if instance.hand_over(options.open_job):
                return 0
            show_message("Job Helper is already open, but it does not answer. Please restart it.")
            return 1
        try:
            last_step = run_app(options, folders, instance)
        finally:
            instance.release()
        if last_step is not None:
            close_logging()  # Windows does not delete files that are in use.
            if text := last_step.run():
                show_message(text)
    except (ConfigError, WindowError, StartError) as error:
        show_message(str(error))
        return 2
    except OSError as error:
        if not is_disk_full(error):
            raise
        show_message(full_disk_text(folders))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

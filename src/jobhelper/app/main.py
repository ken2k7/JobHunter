"""Entry point for Dad's app."""

from __future__ import annotations

import argparse
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from jobhelper import __version__
from jobhelper.app.db.store import Database
from jobhelper.app.server import LocalServer
from jobhelper.app.state import AppState
from jobhelper.shared.config import ConfigError, load_app_config
from jobhelper.shared.logging import configure_logging, log_event
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import AppFolders


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobhelper", description="Job Helper")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--mode", choices=["dad", "standalone"], default="dad")
    parser.add_argument("--engine", choices=["mock"], help="AI engine for standalone mode")
    parser.add_argument("--data", type=Path, help="folder for all files, for development")
    return parser


def choose_folders(data: Path | None, *, sample: bool) -> AppFolders:
    """Sample data never mixes with Dad's real records or files."""
    folders = AppFolders.default()
    if data is None and sample:
        data = folders.data_root.with_name("JobHelperSample")
    if data is not None:
        return AppFolders(data / "app", data / "files")
    config = load_app_config(folders.config)
    if config.files_folder:
        return AppFolders(folders.data_root, Path(config.files_folder))
    return folders


def open_state(options: argparse.Namespace) -> AppState:
    sample = options.engine == "mock"
    if sample and options.mode != "standalone":
        raise ConfigError("Sample data needs --mode standalone.")
    folders = choose_folders(options.data, sample=sample)
    configure_logging(folders.logs, "app.log")
    db = Database(folders.database, folders.backups)
    db.daily_backup(utc_now().astimezone().date())
    return AppState(folders=folders, db=db, mode=options.mode, sample_data=sample)


def main(argv: Sequence[str] | None = None) -> int:
    options = build_parser().parse_args(argv)
    try:
        state = open_state(options)
    except ConfigError as error:
        sys.stderr.write(f"{error}\n")
        return 2
    server = LocalServer(state)
    server.start()
    log_event("app_started", version=__version__, mode=state.mode)
    # The desktop window comes with the next commit. Until then, a browser can open this.
    sys.stdout.write(f"{server.address}\n")
    sys.stdout.flush()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        state.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

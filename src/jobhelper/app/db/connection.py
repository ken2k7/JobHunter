"""SQLite connection, numbered migrations and backups (SPEC.md Section 10)."""

from __future__ import annotations

import errno
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Literal

from jobhelper.shared.models import utc_now, utc_text

BACKUPS_KEPT = 14
_MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
_DAILY_NAME = re.compile(r"^jobhelper-\d{4}-\d{2}-\d{2}\.db$")
_UPDATE_NAME = re.compile(r"^before-update-\d{4}-\d{8}T\d{6}Z\.db$")


class DatabaseDamagedError(RuntimeError):
    """The database file cannot be read. It is left untouched so it can be recovered."""


class DatabaseUnavailableError(RuntimeError):
    """The file is probably fine, but this laptop cannot use it now."""

    def __init__(self, reason: Literal["disk_full", "blocked"]) -> None:
        super().__init__(reason)
        self.reason = reason


class DatabaseTooNewError(RuntimeError):
    """The database was made by a newer version of Job Helper."""


_BLOCKED = {
    sqlite3.SQLITE_PERM,
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_NOMEM,
    sqlite3.SQLITE_READONLY,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_CANTOPEN,
}


def is_disk_full(error: BaseException) -> bool:
    if isinstance(error, sqlite3.Error):
        return _code(error) == sqlite3.SQLITE_FULL
    # 112 and 39 are ERROR_DISK_FULL and ERROR_HANDLE_DISK_FULL of Windows.
    full = {errno.ENOSPC, errno.EDQUOT}
    return isinstance(error, OSError) and (
        error.errno in full or getattr(error, "winerror", None) in (39, 112)
    )


def _code(error: sqlite3.Error) -> int | None:
    code: int | None = getattr(error, "sqlite_errorcode", None)
    return None if code is None else code & 0xFF  # The rest says more about the same problem.


def _explain(error: sqlite3.DatabaseError, path: Path) -> RuntimeError:
    """Only real damage may lead to an older backup."""
    if is_disk_full(error):
        return DatabaseUnavailableError("disk_full")
    if _code(error) in _BLOCKED:
        return DatabaseUnavailableError("blocked")
    return DatabaseDamagedError(str(path))


@dataclass(frozen=True)
class Migration:
    version: int
    sql: str


def load_migrations() -> list[Migration]:
    found = []
    for item in resources.files("jobhelper.app.db").joinpath("migrations").iterdir():
        match = _MIGRATION_NAME.match(item.name)
        if match:
            found.append(Migration(int(match[1]), item.read_text(encoding="utf-8")))
    found.sort(key=lambda m: m.version)
    if [m.version for m in found] != list(range(1, len(found) + 1)):
        raise RuntimeError("Migration numbers must start at 1 without gaps")
    return found


def connect(path: Path) -> sqlite3.Connection:
    """Open the database with the settings every connection needs."""
    try:
        connection = sqlite3.connect(path, isolation_level=None, timeout=5)
    except sqlite3.DatabaseError as error:
        raise _explain(error, path) from error
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError as error:
        connection.close()
        raise _explain(error, path) from error
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Everything inside succeeds together or is rolled back."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def schema_version(connection: sqlite3.Connection) -> int:
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if exists is None:
        return 0
    row = connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0])


def _statements(sql: str) -> Iterator[str]:
    """Split a script so each statement runs inside our own transaction."""
    pending = ""
    for line in sql.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise ValueError("A migration ends in the middle of a statement")


def migrate(
    connection: sqlite3.Connection,
    backup_folder: Path,
    migrations: list[Migration] | None = None,
) -> int:
    """Apply missing migrations, after a backup when there is something to lose."""
    available = load_migrations() if migrations is None else migrations
    current = schema_version(connection)
    if current > len(available):
        raise DatabaseTooNewError(f"Database version {current}, app version {len(available)}")
    missing = [m for m in available if m.version > current]
    if missing and current > 0:
        stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
        backup(connection, backup_folder / f"before-update-{current:04d}-{stamp}.db")
    for migration in missing:
        with transaction(connection):
            for statement in _statements(migration.sql):
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (migration.version, utc_text(utc_now())),
            )
    return len(available)


def open_database(path: Path, backup_folder: Path) -> sqlite3.Connection:
    """Open, check and update the database. Damage is reported, never repaired silently."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    try:
        check_integrity(connection)
        migrate(connection, backup_folder)
    except sqlite3.DatabaseError as error:
        connection.close()
        raise _explain(error, path) from error
    except BaseException:
        connection.close()
        raise
    return connection


def check_integrity(connection: sqlite3.Connection) -> None:
    result = connection.execute("PRAGMA quick_check").fetchone()
    if result is None or result[0] != "ok":
        raise sqlite3.DatabaseError("quick_check failed")


def backup(connection: sqlite3.Connection, target: Path) -> Path:
    """Copy a live database with SQLite's backup API, then check the copy."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.part")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(partial)) as copy:
        connection.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        check_integrity(copy)
    partial.replace(target)
    return target


def daily_backup(connection: sqlite3.Connection, folder: Path, today: date) -> Path | None:
    """Make at most one backup a day and keep the newest 14."""
    target = folder / f"jobhelper-{today.isoformat()}.db"
    created = None if target.exists() else backup(connection, target)
    for old in daily_backups(folder)[BACKUPS_KEPT:]:
        old.unlink()
    return created


def daily_backups(folder: Path) -> list[Path]:
    """Daily backups, newest first. Other files in the folder are ignored."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if _DAILY_NAME.match(p.name)), reverse=True)


def newest_backup(folder: Path) -> Path | None:
    """The newest copy that can really be read. Copies from before an update count too."""
    if not folder.is_dir():
        return None
    found = [p for p in folder.iterdir() if _DAILY_NAME.match(p.name) or _UPDATE_NAME.match(p.name)]
    for path in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as copy:
                check_integrity(copy)
                if schema_version(copy) > 0:
                    return path
        except sqlite3.DatabaseError:
            continue
    return None


def restore(backup_file: Path, database: Path) -> Path | None:
    """Put a checked backup in place. The old file is kept beside it, never deleted.

    The database must be closed first. Returns where the old file was moved.
    """
    with closing(sqlite3.connect(f"{backup_file.resolve().as_uri()}?mode=ro", uri=True)) as source:
        check_integrity(source)
        partial = database.with_name(f".{database.name}.restore")
        partial.unlink(missing_ok=True)
        with closing(sqlite3.connect(partial)) as copy:
            source.backup(copy)
    kept: Path | None = None
    if database.exists():
        stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
        kept = database.with_name(f"{database.stem}-damaged-{stamp}{database.suffix}")
        number = 2
        while kept.exists():
            kept = database.with_name(f"{database.stem}-damaged-{stamp}-{number}{database.suffix}")
            number += 1
        for suffix in ("-wal", "-shm"):
            side_file = database.with_name(database.name + suffix)
            if side_file.exists():
                side_file.replace(kept.with_name(kept.name + suffix))
        database.replace(kept)
    partial.replace(database)
    return kept

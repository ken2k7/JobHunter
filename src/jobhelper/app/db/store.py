"""Short database connections that any thread can use."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

from jobhelper.app.db.connection import connect, daily_backup, open_database, transaction


class Database:
    def __init__(self, path: Path, backups: Path) -> None:
        self.path = path
        self.backups = backups
        # This one stays open. Otherwise SQLite would tidy its log after every request.
        self._keeper = open_database(path, backups)
        self.changes = 0  # Goes up after every saved change, so others can see that there is one.

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        with closing(connect(self.path)) as connection:
            yield connection

    @contextmanager
    def writing(self) -> Iterator[sqlite3.Connection]:
        """Everything inside is saved together, or not at all."""
        with closing(connect(self.path)) as connection, transaction(connection):
            yield connection
            is_changed = connection.total_changes > 0
        self.changes += is_changed

    def daily_backup(self, today: date) -> Path | None:
        with self.reading() as connection:
            return daily_backup(connection, self.backups, today)

    def close(self) -> None:
        self._keeper.close()

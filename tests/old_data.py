"""What an older version of Job Helper left on a laptop, to prove that an update keeps all of it.

``old_versions`` has the records of the fictional sample person, exactly as each version wrote them.
Never change these files. After a release, save the records of that version, too:

    uv run python -m tests.old_data save

The test of the installers (``packaging/test-installers.ps1``) uses ``fill`` and ``check``.
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from jobhelper import __version__

RECORDS = Path(__file__).with_name("old_versions")
# The app itself goes on writing here. Everything else belongs to Dad.
_LIVES_ON = {"schema_migrations", "excel_snapshot"}
_OWN_SETTINGS = {"window", "excel_digest", "excel_is_newer", "claude_updated_at"}


def dump(connection: sqlite3.Connection) -> str:
    return "\n".join(connection.iterdump()) + "\n"


def save() -> Path:
    """The records that this version makes: one search, and what Dad did with its jobs."""
    from jobhelper.app.tour import fill_tour
    from tests.integration.app_tools import running_app

    now = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    with (
        TemporaryDirectory(prefix="jh", ignore_cleanup_errors=True) as folder,
        running_app(Path(folder), clock=lambda: now) as app,
    ):
        fill_tour(app.state)
        app.state.files.make_waiting()
        app.state.settings.write(helper_name="Alex", text_size="extra_large")
        client = app.client
        added = client.post("/api/statuses", json={"label": "Second interview", "color": "purple"})
        assert added.is_success, added.text
        first, second, third = client.get("/api/jobs").json()["jobs"][:3]
        for job, change in (
            (first, {"status_id": "applied", "note": "Applied with the new resume."}),
            (second, {"status_id": "interview", "follow_up_on": date(2027, 1, 4).isoformat()}),
            (third, {"status_id": added.json()["statuses"][-1]["id"]}),
        ):
            given = {"updated_at": job["updated_at"], **change}
            assert client.patch(f"/api/jobs/{job['id']}", json=given).is_success
        with app.state.db.writing() as db:
            db.execute(
                "INSERT INTO chats (job_id, created_at, updated_at) VALUES (?, ?, ?)",
                (first["id"], "2026-12-24T09:00:00Z", "2026-12-24T09:01:00Z"),
            )
            for role, text in (
                ("user", "What should I write about my notice period?"),
                ("assistant", "You can write: My notice period is one month."),
            ):
                db.execute(
                    "INSERT INTO chat_messages (chat_id, role, content, had_image, state, "
                    "created_at) SELECT MAX(id), ?, ?, 0, 'complete', ? FROM chats",
                    (role, text, "2026-12-24T09:01:00Z"),
                )
        with app.state.db.reading() as db:
            text = dump(db)
    target = RECORDS / f"{__version__}.sql"
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def versions() -> list[str]:
    return sorted(path.stem for path in RECORDS.glob("*.sql"))


def _old(version: str) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript((RECORDS / f"{version}.sql").read_text(encoding="utf-8"))
    return connection


def _files(old: sqlite3.Connection, root: Path) -> Iterator[tuple[Path, bytes]]:
    """Dad has edited each of them, so none may be written again."""
    for row in old.execute("SELECT path FROM files"):
        yield root.joinpath(*row["path"].split("/")), f"Dad's words in {row['path']}".encode()


def fill(version: str, database: Path, files: Path) -> None:
    """Only for a folder without data."""
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise SystemExit("There is data already.")
    with closing(_old(version)) as old, closing(sqlite3.connect(database)) as target:
        old.backup(target)
        for path, content in _files(old, files):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)


def lost(version: str, database: Path, files: Path) -> list[str]:
    """Everything that is not there any more, or not as it was."""
    problems = []
    with closing(_old(version)) as old, closing(sqlite3.connect(database)) as new:
        new.row_factory = sqlite3.Row
        tables = old.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        for (table,) in map(tuple, tables):
            if table in _LIVES_ON or table.startswith("sqlite_"):
                continue
            key = next(
                row["name"] for row in old.execute(f"PRAGMA table_info({table})") if row["pk"]
            )
            for row in old.execute(f"SELECT * FROM {table}"):
                if table == "settings" and row["key"] in _OWN_SETTINGS:
                    continue
                name = f"{table} {row[key]}"
                now = new.execute(f"SELECT * FROM {table} WHERE {key} = ?", (row[key],)).fetchone()
                if now is None:
                    problems.append(name)
                    continue
                problems += [f"{name}: {c}" for c in row.keys() if row[c] != now[c]]  # noqa: SIM118
        problems += [
            f"file {path.name}"
            for path, content in _files(old, files)
            if not path.is_file() or path.read_bytes() != content
        ]
    return problems


def main(arguments: list[str]) -> int:
    match arguments:
        case ["save"]:
            sys.stdout.write(f"{save()}\n")
        case ["fill", version, database, files]:
            fill(version, Path(database), Path(files))
        case ["check", version, database, files]:
            if problems := lost(version, Path(database), Path(files)):
                sys.stdout.write("\n".join(["This was lost or changed:", *problems, ""]))
                return 1
            sys.stdout.write("Everything is still there.\n")
        case _:
            sys.stdout.write(f"{__doc__}\n")
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

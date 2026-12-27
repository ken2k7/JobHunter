from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest

from jobhelper.app.db.connection import (
    DatabaseDamagedError,
    DatabaseTooNewError,
    Migration,
    backup,
    connect,
    daily_backup,
    daily_backups,
    load_migrations,
    migrate,
    open_database,
    restore,
    schema_version,
    transaction,
)

NOW = "2026-12-24T12:00:00Z"
REQUEST = "7c1b5b3e-6a53-4b4e-9a5c-0f1b0a3f2d11"


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_database(tmp_path / "data" / "jobhelper.db", tmp_path / "Backups")
    yield connection
    connection.close()


def add_job(db: sqlite3.Connection, **changes: object) -> int:
    values: dict[str, object] = {
        "batch_id": 1,
        "position": 1,
        "fingerprint": "a",
        "company": "Example Logistics",
        "title": "Operations Supervisor",
        "posting_url": "https://example.com/1",
        "canonical_url": "https://example.com/1",
        "source": "company_site",
        "description_text": "text",
        "verification_json": "{}",
        "fit_score": 82,
        "fit_label": "strong",
        "fit_json": "{}",
        "notes_json": "{}",
        "resume_json": "{}",
        "changes_json": "[]",
        "created_at": NOW,
        "updated_at": NOW,
        **changes,
    }
    names = ", ".join(values)
    marks = ", ".join("?" * len(values))
    cursor = db.execute(f"INSERT INTO jobs ({names}) VALUES ({marks})", tuple(values.values()))
    return int(cursor.lastrowid or 0)


@pytest.fixture
def db_with_batch(db: sqlite3.Connection) -> sqlite3.Connection:
    add_batch(db)
    return db


def add_batch(db: sqlite3.Connection) -> None:
    db.execute(
        "INSERT INTO profiles (version, data_json, state, created_at)"
        " VALUES (1, '{}', 'approved', ?)",
        (NOW,),
    )
    db.execute(
        "INSERT INTO requests (id, type, state, created_at, updated_at)"
        " VALUES (?, 'batch', 'queued', ?, ?)",
        (REQUEST, NOW, NOW),
    )
    db.execute(
        "INSERT INTO batches (request_id, local_date, day_number, profile_id, preferences_json,"
        " created_at) VALUES (?, '2026-12-24', 1, 1, '{}', ?)",
        (REQUEST, NOW),
    )


def test_new_database_has_settings_tables_and_statuses(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert schema_version(db) == len(load_migrations())
    labels = [r["label"] for r in db.execute("SELECT label FROM statuses ORDER BY sort_order")]
    assert labels == [
        "To apply",
        "Applying",
        "Applied",
        "Interview",
        "Offer",
        "Rejected",
        "Not interested",
        "Closed",
    ]


def test_opening_again_changes_nothing(tmp_path: Path) -> None:
    for _ in range(2):
        connection = open_database(tmp_path / "jobhelper.db", tmp_path / "Backups")
        count = connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        assert count == len(load_migrations())
        connection.close()
    assert not (tmp_path / "Backups").exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"fit_score": 101},
        {"fit_label": "weak"},
        {"batch_id": 99},
        {"status_id": "missing"},
        {"files_state": "maybe"},
        {"company": None},
    ],
)
def test_constraints_refuse_bad_jobs(
    db_with_batch: sqlite3.Connection, changes: dict[str, object]
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        add_job(db_with_batch, **changes)


def test_the_same_job_cannot_be_stored_twice(db_with_batch: sqlite3.Connection) -> None:
    add_job(db_with_batch)
    with pytest.raises(sqlite3.IntegrityError, match="fingerprint"):
        add_job(db_with_batch, position=2)


def test_only_one_profile_can_be_approved(db_with_batch: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db_with_batch.execute(
            "INSERT INTO profiles (version, data_json, state, created_at)"
            " VALUES (2, '{}', 'approved', ?)",
            (NOW,),
        )


def test_status_labels_ignore_capital_letters(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO statuses (id, label, color, sort_order) VALUES ('x', 'APPLIED', 'red', 9)"
        )


def test_deleting_a_job_deletes_its_history(db_with_batch: sqlite3.Connection) -> None:
    job = add_job(db_with_batch)
    db_with_batch.execute(
        "INSERT INTO job_events (job_id, kind, origin, created_at) VALUES (?, 'created', 'app', ?)",
        (job, NOW),
    )
    db_with_batch.execute("DELETE FROM jobs WHERE id = ?", (job,))
    assert db_with_batch.execute("SELECT COUNT(*) FROM job_events").fetchone()[0] == 0


def test_transaction_rolls_back_everything(db: sqlite3.Connection) -> None:
    def change_and_fail() -> None:
        with transaction(db):
            db.execute("UPDATE statuses SET label = 'Changed' WHERE id = 'applied'")
            raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        change_and_fail()
    label = db.execute("SELECT label FROM statuses WHERE id = 'applied'").fetchone()[0]
    assert label == "Applied"


def test_update_makes_a_backup_first(db: sqlite3.Connection, tmp_path: Path) -> None:
    newest = len(load_migrations())
    extra = Migration(newest + 1, "CREATE TABLE extra (id INTEGER PRIMARY KEY);\n")
    assert migrate(db, tmp_path / "Backups", [*load_migrations(), extra]) == newest + 1
    [saved] = (tmp_path / "Backups").glob(f"before-update-{newest:04d}-*.db")
    copy = connect(saved)
    assert schema_version(copy) == newest
    copy.close()


def test_the_first_version_can_be_updated(tmp_path: Path) -> None:
    """Dad installs a new version over the old one and keeps everything."""
    path = tmp_path / "jobhelper.db"
    old = connect(path)
    migrate(old, tmp_path / "Backups", load_migrations()[:1])
    add_batch(old)
    old.close()
    updated = open_database(path, tmp_path / "Backups")
    assert schema_version(updated) == len(load_migrations())
    assert updated.execute("SELECT instructions FROM batches").fetchone()[0] == ""
    updated.close()


def test_failed_update_leaves_the_old_version(db: sqlite3.Connection, tmp_path: Path) -> None:
    newest = len(load_migrations())
    broken = Migration(
        newest + 1, "CREATE TABLE extra (id INTEGER);\nINSERT INTO missing VALUES (1);\n"
    )
    with pytest.raises(sqlite3.OperationalError):
        migrate(db, tmp_path / "Backups", [*load_migrations(), broken])
    assert schema_version(db) == newest
    assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'extra'").fetchone() is None


def test_newer_database_is_refused(db: sqlite3.Connection, tmp_path: Path) -> None:
    db.execute("INSERT INTO schema_migrations VALUES (99, ?)", (NOW,))
    with pytest.raises(DatabaseTooNewError):
        migrate(db, tmp_path / "Backups")


def test_daily_backup_runs_once_a_day_and_keeps_fourteen(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    folder = tmp_path / "Backups"
    folder.mkdir()
    (folder / "my own file.db").write_text("keep me")
    start = date(2026, 12, 1)
    for offset in range(20):
        assert daily_backup(db, folder, start + timedelta(days=offset)) is not None
    assert daily_backup(db, folder, start + timedelta(days=19)) is None
    names = [p.name for p in daily_backups(folder)]
    assert len(names) == 14
    assert names[0] == "jobhelper-2026-12-20.db"
    assert (folder / "my own file.db").exists()


def test_backup_and_restore_return_the_same_data(tmp_path: Path) -> None:
    path = tmp_path / "data" / "jobhelper.db"
    connection = open_database(path, tmp_path / "Backups")
    connection.execute("UPDATE statuses SET label = 'Sent' WHERE id = 'applied'")
    saved = backup(connection, tmp_path / "Backups" / "copy.db")
    connection.execute("UPDATE statuses SET label = 'Later change' WHERE id = 'applied'")
    connection.close()

    kept = restore(saved, path)
    assert kept is not None
    assert kept.exists()
    connection = open_database(path, tmp_path / "Backups")
    label = connection.execute("SELECT label FROM statuses WHERE id = 'applied'").fetchone()[0]
    assert label == "Sent"
    connection.close()


def test_damaged_database_is_reported_and_kept(tmp_path: Path) -> None:
    path = tmp_path / "jobhelper.db"
    path.write_bytes(b"this is not a database" * 100)
    before = path.read_bytes()
    with pytest.raises(DatabaseDamagedError):
        open_database(path, tmp_path / "Backups")
    assert path.read_bytes() == before

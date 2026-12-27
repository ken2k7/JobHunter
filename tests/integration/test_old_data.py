"""An update keeps everything (SPEC.md Section 20.1). This version opens older records."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from jobhelper import __version__
from jobhelper.app.db.connection import load_migrations
from jobhelper.app.main import make_daily_backup
from jobhelper.app.recovery import open_records
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import AppFolders
from tests.integration.app_tools import running_app
from tests.old_data import fill, lost, main, versions


def refuse(_: str) -> bool:
    raise AssertionError("An update must not ask Dad about his records.")


def applied(database: Path) -> list[int]:
    with closing(sqlite3.connect(database)) as db:
        return [row[0] for row in db.execute("SELECT version FROM schema_migrations ORDER BY 1")]


def test_there_are_records_of_the_first_version_that_dad_used() -> None:
    assert "0.10.0" in versions()


@pytest.mark.parametrize("version", versions())
def test_everything_is_still_there_after_an_update(tmp_path: Path, version: str) -> None:
    folders = AppFolders(tmp_path / "app", tmp_path / "files")
    folders.data_root.mkdir()
    folders.config.write_text("[gemini]\nstop_qar = 12\n", encoding="utf-8")
    fill(version, folders.database, folders.files_root)
    before = applied(folders.database)
    newest = [migration.version for migration in load_migrations()]
    assert before == newest[: len(before)]

    db = open_records(folders, refuse)
    make_daily_backup(db, utc_now().date())
    db.close()
    assert applied(folders.database) == newest
    assert lost(version, folders.database, folders.files_root) == []
    copies = list(folders.backups.glob(f"before-update-{before[-1]:04d}-*.db"))
    assert len(copies) == (1 if before != newest else 0), "the records before the change are kept"
    for copy in copies:
        assert applied(copy) == before
        assert lost(version, copy, folders.files_root) == []

    with running_app(tmp_path) as app:
        client = app.client
        session = client.get("/api/session").json()
        assert (session["version"], session["setup_complete"]) == (__version__, True)
        assert (session["text_size"], session["helper_name"]) == ("extra_large", "Alex")
        assert client.get("/api/profile").json()["approved"]
        assert client.get("/api/preferences").is_success
        assert client.get("/api/contact").is_success
        assert "Second interview" in {
            status["label"] for status in client.get("/api/statuses").json()["statuses"]
        }
        jobs = client.get("/api/jobs").json()["jobs"]
        assert len(jobs) == 8
        for job in jobs:
            assert client.get(f"/api/jobs/{job['id']}").is_success
        notes = {client.get(f"/api/jobs/{job['id']}").json()["note"] for job in jobs}
        assert "Applied with the new resume." in notes
        assert len(client.get("/api/batches").json()["batches"]) == 1
        [chat] = [
            messages
            for job in jobs
            if (messages := client.get(f"/api/chats/{job['id']}").json()["messages"])
        ]
        assert len(chat) == 2
        app.state.files.make_waiting()  # Files that Dad changed are never written again.
    assert lost(version, folders.database, folders.files_root) == []
    assert "stop_qar = 12" in folders.config.read_text("utf-8")


def test_the_check_notices_what_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The test of the installers trusts it."""
    database, files = tmp_path / "data" / "jobhelper.db", tmp_path / "files"
    where = ["0.10.0", str(database), str(files)]
    assert main(["fill", *where]) == 0
    assert main(["check", *where]) == 0
    with pytest.raises(SystemExit):
        main(["fill", *where])
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM chat_messages WHERE id = 1")
        db.execute("UPDATE settings SET value_json = '\"large\"' WHERE key = 'text_size'")
    next(files.rglob("*.docx")).write_bytes(b"new")
    capsys.readouterr()
    assert main(["check", *where]) == 1
    said = capsys.readouterr().out
    assert "chat_messages 1" in said
    assert "settings text_size: value_json" in said
    assert "file " in said

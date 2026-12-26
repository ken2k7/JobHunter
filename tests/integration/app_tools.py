"""Dad's app without a window, for tests."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from jobhelper.app.db.store import Database
from jobhelper.app.documents.word import WordError
from jobhelper.app.security import Access
from jobhelper.app.server import create_app, protect
from jobhelper.app.state import AppState
from jobhelper.shared.models import utc_now, utc_text
from jobhelper.shared.paths import AppFolders

PORT = 54321
ADDRESS = f"http://127.0.0.1:{PORT}"


class PretendWord:
    """Tests never start the real Word. ``None`` pages means that it is not installed."""

    def __init__(self, pages: Callable[[Path], int] | None = None) -> None:
        self.pages = pages
        self.counted = 0

    def is_installed(self) -> bool:
        return self.pages is not None

    def count_pages(self, document: Path) -> int:
        self.counted += 1
        if self.pages is None:
            raise WordError("not_installed")
        return self.pages(document)

    def save_pdf(self, document: Path, target: Path) -> None:
        target.write_bytes(b"%PDF-1.7 pretend " + document.read_bytes()[:8])


class AppUnderTest:
    def __init__(self, root: Path, **options: Any) -> None:
        self.root = root
        self.opened: list[str] = []  # Tests never open a real browser.
        self.shown: list[Path] = []  # Nor Word or a folder window.
        self.selected: list[Path] = []  # Files that were shown in their folder.
        self.bin = root / "bin"  # Nor the real Recycle Bin.
        self.folders = AppFolders(root / "app", root / "files")
        self.state = AppState(
            folders=self.folders,
            db=Database(self.folders.database, self.folders.backups),
            **{
                "open_link": self._open_link,
                "open_path": self.shown.append,
                "show_in_folder": self.selected.append,
                "word": PretendWord(),
                "move_to_bin": self._move_to_bin,
                **options,
            },
        )
        self.access = Access(port=PORT)
        self.interface = root / "interface"
        self.interface.mkdir(exist_ok=True)
        (self.interface / "index.html").write_text("<title>Job Helper</title>", encoding="utf-8")
        (self.interface / "assets").mkdir(exist_ok=True)
        (self.interface / "assets" / "app.js").write_text("1", encoding="utf-8")
        self.api = create_app(self.state, self.interface, self.access.style_nonce)
        self.client = self.new_client(Authorization=f"Bearer {self.access.token}")

    def _open_link(self, url: str) -> bool:
        self.opened.append(url)
        return True

    def _move_to_bin(self, path: Path) -> None:
        self.bin.mkdir(exist_ok=True)
        path.rename(self.bin / path.name)

    def new_client(self, **headers: str) -> TestClient:
        return TestClient(
            protect(self.api, self.access),
            base_url=ADDRESS,
            headers=headers,
            raise_server_exceptions=False,
        )

    def connect_folder(self, *, online: bool = True, **heartbeat: Any) -> Path:
        """A shared folder that the Helper's laptop has set up."""
        folder = self.root / "exchange"
        (folder / "worker").mkdir(parents=True, exist_ok=True)
        (folder / "protocol.json").write_text('{"protocol_version": 1}', encoding="utf-8")
        if online:
            beat = {
                "worker_version": "1",
                "at": utc_text(utc_now()),
                "state": "idle",
                "engine": "mock",
                "engine_ready": True,
                **heartbeat,
            }
            (folder / "worker" / "heartbeat.json").write_text(json.dumps(beat), encoding="utf-8")
        self.state.settings.write(exchange_folder=str(folder))
        return folder


@contextmanager
def running_app(root: Path, **options: Any) -> Iterator[AppUnderTest]:
    app = AppUnderTest(root, **options)
    try:
        yield app
    finally:
        app.state.db.close()

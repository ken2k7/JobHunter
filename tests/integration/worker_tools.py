"""A worker whose requests wait until the test lets them go on."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

import keyring
from keyring.backend import KeyringBackend
from keyring.errors import KeyringLocked, PasswordDeleteError

from jobhelper.shared.config import WorkerConfig
from jobhelper.shared.engines.base import AIResult, AITask, CancelToken, EngineHealth
from jobhelper.shared.engines.mock import MockEngine
from jobhelper.shared.exchange import AppExchange, WorkerExchange, build_request
from jobhelper.shared.models import ProfilePayload
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.context import Context
from jobhelper.worker.runner import Plan, Stage, Worker
from jobhelper.worker.service import WorkerService

KEY = "AIza" + "x" * 35  # Looks like a Gemini key and is none.


def until(condition: Callable[[], Any], seconds: float = 10) -> None:
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, "this did not happen in time"
        time.sleep(0.01)


class FakeRegistry:
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.opened: set[tuple[str, str]] = set()

    def OpenKey(self, root: str, path: str) -> Any:
        self.opened.add((root, path))
        return nullcontext("key")

    def CreateKeyEx(self, root: str, path: str, _: int, access: int) -> Any:
        assert access == self.KEY_SET_VALUE
        return self.OpenKey(root, path)

    def QueryValueEx(self, _: Any, name: str) -> tuple[str, int]:
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, _: Any, name: str, _reserved: int, kind: int, value: str) -> None:
        assert kind == self.REG_SZ
        self.values[name] = value

    def DeleteValue(self, _: Any, name: str) -> None:
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


class MemoryKeyring(KeyringBackend):
    priority = 1.0  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.saved: dict[tuple[str, str], str] = {}
        self.locked = False

    def get_password(self, service: str, username: str) -> str | None:
        if self.locked:
            raise KeyringLocked
        return self.saved.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.locked:
            raise KeyringLocked
        self.saved[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.locked:
            raise KeyringLocked
        if (service, username) not in self.saved:
            raise PasswordDeleteError
        del self.saved[service, username]


@contextmanager
def memory_keyring() -> Iterator[MemoryKeyring]:
    """No test can reach the real password store."""
    real, fake = keyring.get_keyring(), MemoryKeyring()
    keyring.set_keyring(fake)
    try:
        yield fake
    finally:
        keyring.set_keyring(real)


class FakeEngine:
    """Has the name of a real engine, but reaches nothing."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.health = EngineHealth(ready=True)

    async def check(self) -> EngineHealth:
        return self.health

    async def run(self, task: AITask, cancel: CancelToken) -> AIResult:
        raise AssertionError("no test asks this engine")


class Bench:
    """One computer with a worker, and the shared folder that Dad's app writes to."""

    def __init__(self, root: Path) -> None:
        self.shared = root / "shared"
        self.shared.mkdir()
        self.folders = WorkerFolders(root / "worker")
        self.app = AppExchange(self.shared)
        self.go_on = threading.Event()
        self.ran: list[str] = []
        self.engines: list[Any] = []
        self.failure: Exception | None = None  # Raised once by the next second stage.
        self.warnings: list[str] = []

    # --- The worker ---

    async def _first(self, context: Context) -> None:
        self.ran.append(f"first {context.request.request_id}")
        context.count(found=12, unique=9, open=4)
        for warning in self.warnings:
            context.warn(warning)

    async def _second(self, context: Context) -> None:
        self.ran.append(f"second {context.request.request_id}")
        if self.failure:
            failure, self.failure = self.failure, None
            raise failure
        while not self.go_on.is_set():
            context.cancel.raise_if_cancelled()
            await asyncio.sleep(0.01)

    def make(self, config: WorkerConfig, folders: WorkerFolders) -> Worker:
        stages = [
            Stage("first", "Searching job websites", self._first),
            Stage("second", "Checking that jobs are still open", self._second),
        ]
        plan = Plan(stages, lambda _: {"batch.json": b"{}"})
        name = config.engine.name
        engine: Any = MockEngine() if name == "mock" else FakeEngine(name)
        self.engines.append(engine)
        own = folders.root / "own"
        own.mkdir(parents=True, exist_ok=True)
        return Worker(
            exchange=WorkerExchange(Path(config.exchange_folder or own)),
            folders=folders,
            config=config,
            engine=engine,
            plans=dict.fromkeys(("batch", "profile", "employer_list"), plan),
        )

    @contextmanager
    def service(self, **options: Any) -> Iterator[WorkerService]:
        """Codex by name only: the made-up engine above never starts a program."""
        chosen = {"exchange_folder": str(self.shared), "engine": {"name": "codex"}, **options}
        service = WorkerService(self.folders, chosen, self.make)
        service.start()
        try:
            until(lambda: service.snapshot["state"] != "starting")
            yield service
        finally:
            service.stop()

    # --- Dad's side ---

    def send(self) -> str:
        request_id = str(uuid.uuid4())
        payload = ProfilePayload(resume_text="Supervised a team")
        self.app.send(build_request(request_id, "profile", payload, None))
        return request_id

    def state(self, request_id: str) -> str | None:
        status = self.app.status(request_id)
        return status.state if status else None

    def checkpoint(self, request_id: str) -> Any:
        path = self.folders.work / request_id / "state.json"
        return json.loads(path.read_text(encoding="utf-8"))

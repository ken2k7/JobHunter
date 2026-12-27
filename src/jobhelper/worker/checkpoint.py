"""Saves finished work so a stopped batch continues where it was (SPEC.md Section 7.2)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from jobhelper import __version__
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import Contract, ProgressCounts, RequestEnvelope, UtcTime
from jobhelper.shared.paths import write_atomic

KEEP_CHECKPOINTS = timedelta(days=14)
SAMPLE_ENGINE = "mock"
_REQUEST_FOLDER = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")

LimitKind = Literal["time", "ai_calls"]


class CheckpointState(Contract):
    request_id: str
    payload_sha256: str
    engine: str = ""
    version: str = ""  # The version of the program that began these stages.
    started_at: UtcTime
    updated_at: UtcTime
    completed: list[str] = Field(default_factory=list)
    ai_calls: int = 0
    elapsed_seconds: float = 0
    warnings: list[str] = Field(default_factory=list)
    counts: ProgressCounts = ProgressCounts()
    limit_reached: LimitKind | None = None
    incomplete: bool = False
    finished: Literal["ready", "partial", "failed", "cancelled"] | None = None


class Checkpoint:
    def __init__(self, folder: Path, state: CheckpointState, prefix: str = "") -> None:
        self.folder = folder
        self.state = state
        self.prefix = prefix

    def part(self, name: str) -> Checkpoint:
        """The same saved work, with files of its own for one more round of searching."""
        return Checkpoint(self.folder, self.state, f"{name}-")

    # Steps inside a stage are remembered next to the stages themselves.

    def is_done(self, step: str) -> bool:
        return f"{self.prefix}{step}" in self.state.completed

    def done(self, step: str) -> None:
        self.state.completed.append(f"{self.prefix}{step}")

    @classmethod
    def open(
        cls, work_folder: Path, request: RequestEnvelope, now: datetime, engine: str = ""
    ) -> Checkpoint:
        """Continue saved work for exactly this request, or start fresh."""
        folder = work_folder / request.request_id
        fresh = CheckpointState(
            request_id=request.request_id,
            payload_sha256=request.payload_sha256,
            engine=engine,
            version=__version__,
            started_at=now,
            updated_at=now,
        )
        try:
            saved = CheckpointState.model_validate_json((folder / "state.json").read_bytes())
        except FileNotFoundError:
            saved = fresh
        except (OSError, ValidationError):
            log_event("checkpoint_damaged", request_id=request.request_id)
            saved = fresh
        if saved.payload_sha256 != request.payload_sha256:
            saved = fresh
        if mixes_samples(saved.engine, engine):
            # Made-up jobs and answers must never get into a real search.
            log_event("checkpoint_of_other_engine", request_id=request.request_id)
            shutil.rmtree(folder)
            saved = fresh
        saved.engine = engine
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "answers").mkdir(exist_ok=True)
        return cls(folder, saved)

    def start_over(self, now: datetime) -> bool:
        """After an update, the saved stages can have another form. The answers of the AI are kept.

        ``False`` if this version saved them itself. Then the problem is another one.
        """
        old = self.state
        if old.version == __version__:
            return False
        for path in self.folder.glob("*.json"):
            path.unlink()
        self.state = CheckpointState(
            request_id=old.request_id,
            payload_sha256=old.payload_sha256,
            engine=old.engine,
            version=__version__,
            started_at=now,
            updated_at=now,
        )
        self.save_state(now)
        return True

    def save_state(self, now: datetime) -> None:
        self.state.updated_at = now
        write_atomic(self.folder / "state.json", self.state.model_dump_json(indent=1).encode())

    def save[T](self, name: str, kind: type[T], value: T) -> None:
        write_atomic(self._path(name), TypeAdapter(kind).dump_json(value, indent=1))

    def load[T](self, name: str, kind: type[T]) -> T:
        return TypeAdapter(kind).validate_json(self._path(name).read_bytes())

    def has(self, name: str) -> bool:
        return self._path(name).is_file()

    def _path(self, name: str) -> Path:
        return self.folder / f"{self.prefix}{name}.json"

    # AI answers are saved by the exact question, so a restart never pays for one twice.

    def _answer_path(self, task: str, prompt: str) -> Path:
        digest = hashlib.sha256(prompt.encode("utf-8", "surrogatepass")).hexdigest()[:32]
        return self.folder / "answers" / f"{task}-{digest}.json"

    def saved_answer(self, task: str, prompt: str) -> Any | None:
        try:
            return json.loads(self._answer_path(task, prompt).read_bytes())
        except (OSError, ValueError):
            return None

    def save_answer(self, task: str, prompt: str, answer: Any) -> None:
        data = json.dumps(answer, ensure_ascii=False).encode("utf-8", "surrogatepass")
        write_atomic(self._answer_path(task, prompt), data)


def mixes_samples(one: str, other: str) -> bool:
    """One of the two engines invents its answers and the other does not."""
    return one != other and SAMPLE_ENGINE in (one, other)


def engine_of_checkpoint(work_folder: Path, request_id: str) -> str | None:
    """The engine that worked on this request before, or ``None`` if it has not begun."""
    try:
        saved = (work_folder / request_id / "state.json").read_bytes()
        return CheckpointState.model_validate_json(saved).engine
    except (OSError, ValidationError):
        return None


def delete_old_checkpoints(
    work_folder: Path, now: datetime, acknowledged: dict[str, datetime]
) -> list[str]:
    """Delete work 14 days after it was acknowledged, cancelled or failed."""
    removed: list[str] = []
    if not work_folder.is_dir():
        return removed
    for folder in work_folder.iterdir():
        if not _REQUEST_FOLDER.match(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        ended = acknowledged.get(folder.name)
        if ended is None:
            try:
                state = CheckpointState.model_validate_json((folder / "state.json").read_bytes())
            except (OSError, ValidationError):
                continue
            if state.finished in {"cancelled", "failed"}:
                ended = state.updated_at
        if ended is not None and now - ended >= KEEP_CHECKPOINTS:
            shutil.rmtree(folder)
            removed.append(folder.name)
    return removed

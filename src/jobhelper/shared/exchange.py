"""The exchange folder protocol (SPEC.md Section 8).

Every file has exactly one writer. ``AppExchange`` and ``WorkerExchange`` can each write and
delete only their own files, which prevents sync conflicts. Every operation can be repeated.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from jobhelper import __version__
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import (
    PROTOCOL_VERSION,
    Acknowledgement,
    CancelRequest,
    ContactDetails,
    Heartbeat,
    ManifestFile,
    ProtocolFile,
    RequestEnvelope,
    RequestType,
    ResultManifest,
    StatusFile,
    utc_now,
)
from jobhelper.shared.paths import write_atomic
from jobhelper.shared.privacy import assert_safe_to_send

POLL_SECONDS = 10
KEEP_AFTER_ACK = timedelta(days=14)
ONLINE_FOR = timedelta(minutes=10)
MAX_REQUEST_BYTES = 5_000_000
MAX_ZIP_BYTES = 50_000_000
MAX_ZIP_FILES = 200
MAX_UNPACKED_BYTES = 200_000_000
MANIFEST = "manifest.json"

_FILE_NAME = re.compile(r"^([0-9a-f-]{36})\.(json|zip)$")
_ZIP_MEMBER = re.compile(r"^(?:[a-z0-9_-]{1,40}/)?[a-z0-9_-]{1,60}\.(?:json|txt)$")

Folder = Literal["requests", "cancel", "acks", "status", "results"]


class ExchangeError(RuntimeError):
    """The folder cannot be used. ``code`` is safe to log and show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class InvalidResultError(ExchangeError):
    """A complete ZIP that must not be imported."""


def canonical_json(value: Any) -> bytes:
    """One exact byte form for a value, so both laptops calculate the same hash."""
    text = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return text.encode("utf-8")


def payload_hash(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def build_request(
    request_id: str,
    kind: RequestType,
    payload: BaseModel,
    contact: ContactDetails | None,
    created_at: datetime | None = None,
) -> RequestEnvelope:
    """Make a request. The privacy guard always runs here, so it cannot be forgotten."""
    data = payload.model_dump(mode="json")
    assert_safe_to_send(data, contact)
    return RequestEnvelope(
        protocol_version=PROTOCOL_VERSION,
        request_id=request_id,
        type=kind,
        created_at=created_at or utc_now(),
        app_version=__version__,
        payload_sha256=payload_hash(data),
        payload=data,
    )


# --- Result ZIP files ---------------------------------------------------------------------


@dataclass(frozen=True)
class ResultPackage:
    manifest: ResultManifest
    files: dict[str, bytes]

    def text(self, path: str) -> str:
        return self.files[path].decode("utf-8")


def _check_member_name(name: str) -> None:
    if not _ZIP_MEMBER.match(name) or ".." in PurePosixPath(name).parts:
        raise InvalidResultError("bad_file_name", "The result contains a file that is not allowed")


def build_result_zip(
    *,
    request_id: str,
    kind: RequestType,
    state: Literal["ready", "partial"],
    engine: str,
    files: Mapping[str, bytes],
) -> bytes:
    """Package result files with a manifest. Fails rather than exceed a protocol limit."""
    for name in files:
        _check_member_name(name)
        if name == MANIFEST:
            raise InvalidResultError("bad_file_name", "The manifest is added automatically")
    if len(files) + 1 > MAX_ZIP_FILES or sum(map(len, files.values())) > MAX_UNPACKED_BYTES:
        raise InvalidResultError("too_large", "The result is larger than the limit")
    manifest = ResultManifest(
        protocol_version=PROTOCOL_VERSION,
        request_id=request_id,
        type=kind,
        state=state,
        created_at=utc_now(),
        worker_version=__version__,
        engine=engine,
        files=[
            ManifestFile(path=name, size=len(data), sha256=hashlib.sha256(data).hexdigest())
            for name, data in sorted(files.items())
        ],
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, manifest.model_dump_json(indent=2))
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    result = buffer.getvalue()
    if len(result) > MAX_ZIP_BYTES:
        raise InvalidResultError("too_large", "The result is larger than the limit")
    return result


def open_result_zip(data: bytes, expected_request_id: str) -> ResultPackage:
    """Check everything in memory. Nothing is ever extracted to a path from the ZIP."""
    if len(data) > MAX_ZIP_BYTES:
        raise InvalidResultError("too_large", "The result is larger than the limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            contents = _read_members(archive)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as error:
        if isinstance(error, ExchangeError):
            raise
        raise InvalidResultError("bad_zip", "The result file cannot be opened") from error

    raw_manifest = contents.pop(MANIFEST, None)
    if raw_manifest is None:
        raise InvalidResultError("no_manifest", "The result has no list of files")
    try:
        manifest = ResultManifest.model_validate_json(raw_manifest)
    except ValidationError as error:
        raise InvalidResultError("bad_manifest", "The list of files is not valid") from error
    if manifest.protocol_version != PROTOCOL_VERSION:
        raise ExchangeError("update_needed", "Job Helper needs an update")
    if manifest.request_id != expected_request_id:
        raise InvalidResultError("wrong_request", "The result belongs to another request")
    listed = {f.path: f for f in manifest.files}
    if len(listed) != len(manifest.files) or listed.keys() != contents.keys():
        raise InvalidResultError("file_list_differs", "The files do not match the list")
    for name, content in contents.items():
        entry = listed[name]
        if entry.size != len(content) or entry.sha256 != hashlib.sha256(content).hexdigest():
            raise InvalidResultError("bad_hash", "A file in the result was changed or damaged")
    return ResultPackage(manifest, contents)


def _read_members(archive: zipfile.ZipFile) -> dict[str, bytes]:
    members = archive.infolist()
    if len(members) > MAX_ZIP_FILES:
        raise InvalidResultError("too_many_files", "The result contains too many files")
    contents: dict[str, bytes] = {}
    remaining = MAX_UNPACKED_BYTES
    for member in members:
        _check_member_name(member.filename)
        mode = member.external_attr >> 16
        if member.is_dir() or (mode and not stat.S_ISREG(mode) and stat.S_IFMT(mode)):
            raise InvalidResultError("bad_file_type", "The result contains a link or folder")
        if member.filename in contents:
            raise InvalidResultError("repeated_file", "The result contains a file twice")
        # Read one byte past the limit. The size written in the ZIP header may be false.
        with archive.open(member) as handle:
            content = handle.read(remaining + 1)
        if len(content) > remaining:
            raise InvalidResultError("too_large", "The result is larger than the limit")
        remaining -= len(content)
        contents[member.filename] = content
    return contents


def _loggable(name: str) -> str:
    """The log accepts only simple signs. A copy can be called "7f3a (1).json"."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80]


# --- Reading and writing the folder -------------------------------------------------------


@dataclass
class _Exchange:
    root: Path
    clock: Callable[[], datetime] = utc_now
    _reported: set[str] = field(default_factory=set, repr=False)

    def _path(self, folder: Folder, request_id: str, suffix: str = "json") -> Path:
        name = f"{request_id}.{suffix}"
        if not _FILE_NAME.match(name):
            raise ValueError("Not a request ID")
        return self.root / folder / name

    def _ids(self, folder: Folder, suffix: str = "json") -> list[str]:
        """Request IDs in a folder. Temporary and conflicted copies are ignored."""
        directory = self.root / folder
        if not directory.is_dir():
            return []
        found = []
        for item in directory.iterdir():
            match = _FILE_NAME.match(item.name)
            if match and match[2] == suffix:
                found.append(match[1])
            elif not item.name.startswith(".") and item.name not in self._reported:
                self._reported.add(item.name)
                log_event("exchange_file_ignored", folder=folder, file=_loggable(item.name))
        return sorted(found)

    def _read[ModelT: BaseModel](
        self, path: Path, model: type[ModelT], limit: int = 1_000_000
    ) -> ModelT | None:
        """``None`` means missing, unfinished or invalid. The caller simply tries later."""
        try:
            with path.open("rb") as handle:
                data = handle.read(limit + 1)
        except OSError:
            return None
        if len(data) > limit:
            log_event("exchange_file_too_large", folder=path.parent.name)
            return None
        try:
            return model.model_validate_json(data)
        except ValidationError:
            return None

    def _write(self, path: Path, model: BaseModel) -> None:
        path.parent.mkdir(exist_ok=True)  # Never make a new root when the real one has moved.
        write_atomic(path, model.model_dump_json(indent=2).encode("utf-8"))

    def check_protocol(self) -> bool:
        """False when the worker has not set the folder up yet."""
        if not self.root.is_dir():
            raise ExchangeError("folder_missing", "The shared folder cannot be found")
        found = self._read(self.root / "protocol.json", ProtocolFile)
        if found is not None and found.protocol_version != PROTOCOL_VERSION:
            raise ExchangeError("update_needed", "Job Helper needs an update")
        return found is not None

    def acknowledgement(self, request_id: str) -> Acknowledgement | None:
        found = self._read(self._path("acks", request_id), Acknowledgement)
        return found if found and found.request_id == request_id else None

    def _delete_after_ack(self, folders: Mapping[Folder, str]) -> list[str]:
        removed = []
        for request_id in self._ids("acks"):
            ack = self.acknowledgement(request_id)
            if ack is None or ack.result != "imported" or self.clock() - ack.at < KEEP_AFTER_ACK:
                continue
            for folder, suffix in folders.items():
                self._path(folder, request_id, suffix).unlink(missing_ok=True)
            removed.append(request_id)
        return removed


class AppExchange(_Exchange):
    """Dad's side: writes ``requests``, ``cancel`` and ``acks``."""

    def send(self, request: RequestEnvelope) -> None:
        data = request.model_dump_json(indent=2).encode("utf-8")
        if len(data) > MAX_REQUEST_BYTES:
            raise ExchangeError("request_too_large", "The request is larger than the limit")
        path = self._path("requests", request.request_id)
        path.parent.mkdir(exist_ok=True)
        write_atomic(path, data)

    def cancel(self, request_id: str) -> None:
        path = self._path("cancel", request_id)
        if not path.exists():
            self._write(path, CancelRequest(request_id=request_id, created_at=self.clock()))

    def acknowledge(
        self, request_id: str, result: Literal["imported", "repackage"] = "imported"
    ) -> None:
        current = self.acknowledgement(request_id)
        if current is None or current.result != result:
            ack = Acknowledgement(request_id=request_id, result=result, at=self.clock())
            self._write(self._path("acks", request_id), ack)

    def heartbeat(self) -> Heartbeat | None:
        return self._read(self.root / "worker" / "heartbeat.json", Heartbeat)

    def worker_online(self) -> bool:
        beat = self.heartbeat()
        return beat is not None and self.clock() - beat.at < ONLINE_FOR

    def status(self, request_id: str) -> StatusFile | None:
        found = self._read(self._path("status", request_id), StatusFile)
        return found if found and found.request_id == request_id else None

    def result(self, request_id: str) -> ResultPackage | None:
        """``None`` while the ZIP is missing or changing.

        ``InvalidResultError`` can also mean that a sync program has written only part of the
        file, so the caller must see the same problem for a while before it asks the worker to
        package the result again.
        """
        path = self._path("results", request_id, "zip")
        try:
            before = path.stat()
            if before.st_size > MAX_ZIP_BYTES:
                raise InvalidResultError("too_large", "The result is larger than the limit")
            data = path.read_bytes()
            after = path.stat()
        except FileNotFoundError:
            return None
        except OSError:
            return None  # The sync program has the file open.
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            return None
        return open_result_zip(data, request_id)

    def _files_of(self, request_id: str) -> list[Path]:
        folders: tuple[Folder, ...] = ("requests", "cancel", "acks", "status")
        paths = [self._path(folder, request_id) for folder in folders]
        return [*paths, self._path("results", request_id, "zip")]

    def count_files(self, request_ids: Iterable[str]) -> int:
        return sum(path.exists() for one in request_ids for path in self._files_of(one))

    def forget(self, request_id: str, *, is_finished: bool) -> None:
        """Deletes everything about a request, also what the worker made for it.

        If the worker may still be working on it, a cancel file stays. It has no personal data.
        """
        if not is_finished:
            self.cancel(request_id)
        kept = None if is_finished else self._path("cancel", request_id)
        for path in self._files_of(request_id):
            if path != kept:
                path.unlink(missing_ok=True)

    def clean_up(self) -> list[str]:
        """Delete this side's files 14 days after the acknowledgement.

        The acknowledgement goes last, and only after the worker has removed its own files,
        because the worker also needs its date.
        """
        removed = self._delete_after_ack({"requests": "json", "cancel": "json"})
        for request_id in removed:
            if not (
                self._path("status", request_id).exists()
                or self._path("results", request_id, "zip").exists()
            ):
                self._path("acks", request_id).unlink(missing_ok=True)
        return removed


class WorkerExchange(_Exchange):
    """Helper's side: writes ``protocol.json``, ``status``, ``results`` and ``worker``."""

    def set_up(self) -> None:
        if not self.check_protocol():
            self._write(
                self.root / "protocol.json", ProtocolFile(protocol_version=PROTOCOL_VERSION)
            )

    def requests(self) -> list[RequestEnvelope]:
        """Complete, valid requests, oldest first."""
        found = [r for r in map(self.request, self._ids("requests")) if r is not None]
        return sorted(found, key=lambda r: (r.created_at, r.request_id))

    def request(self, request_id: str) -> RequestEnvelope | None:
        path = self._path("requests", request_id)
        try:
            with path.open("rb") as handle:
                data = handle.read(MAX_REQUEST_BYTES + 1)
        except OSError:
            return None
        if len(data) > MAX_REQUEST_BYTES:
            log_event("request_too_large", request_id=request_id)
            return None
        try:
            raw = json.loads(data)
            # Compare hashes before looking inside: the file may be only partly synced.
            if raw["payload_sha256"] != payload_hash(raw["payload"]):
                return None
            request = RequestEnvelope.model_validate(raw)
        except (ValueError, KeyError, TypeError, RecursionError):
            return None
        if request.protocol_version != PROTOCOL_VERSION or request.request_id != request_id:
            log_event("request_refused", request_id=request_id)
            return None
        return request

    def is_cancelled(self, request_id: str) -> bool:
        # The file name alone is a clear signal, even while its content is still syncing.
        return self._path("cancel", request_id).exists()

    def read_status(self, request_id: str) -> StatusFile | None:
        return self._read(self._path("status", request_id), StatusFile)

    def write_status(self, status: StatusFile) -> None:
        self._write(self._path("status", status.request_id), status)

    def write_result(self, request_id: str, data: bytes) -> None:
        open_result_zip(data, request_id)  # Never publish something the app would refuse.
        path = self._path("results", request_id, "zip")
        path.parent.mkdir(exist_ok=True)
        write_atomic(path, data)

    def write_heartbeat(self, heartbeat: Heartbeat) -> None:
        self._write(self.root / "worker" / "heartbeat.json", heartbeat)

    def clean_up(self) -> list[str]:
        return self._delete_after_ack({"status": "json", "results": "zip"})

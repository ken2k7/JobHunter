"""Gets a new version of Job Helper with one button (SPEC.md Section 20.1).

Only for the program that the installer for one laptop put here, because that installer is the one
that everybody can download. The address of every download is made here from the version number.
Nothing about Dad is sent. The installer replaces only the program: records, settings and files are
in other folders, and the search program saves its place before it closes.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ValidationError

from jobhelper import __version__
from jobhelper.app.services.settings import Settings
from jobhelper.shared.logging import log_event
from jobhelper.shared.models import utc_now, utc_text
from jobhelper.shared.paths import sha256_file
from jobhelper.shared.space import free_space

REPOSITORY = "ken2k7/JobHunter"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
DOWNLOADS = f"https://github.com/{REPOSITORY}/releases/download"
PAGE = f"https://github.com/{REPOSITORY}#readme"  # What Dad sees, if he wants to do it himself.
INSTALLER, SUMS = "Install-Job-Helper.exe", "SHA256SUMS.txt"
# GitHub sends every download on to its own store of files.
_STORE = ".githubusercontent.com"
# The installer waits until this app has closed, and opens the new one (packaging/installer).
OPTIONS = ("/SILENT", "/NORESTART", "/OPENAGAIN=1")

LOOK_SECONDS = 10 * 60.0
LOOK_AFTER = timedelta(days=1)
TRY_AGAIN_AFTER = timedelta(hours=1)  # Without internet, for example.
CLOSE_AFTER = 3.0  # Seconds to read why the window closes. Words that Dad typed are saved by then.
FINISH_SECONDS = 90.0  # The search program saves its place first.
MOST_REDIRECTS = 5
MOST_TEXT = 1_000_000
MOST_BYTES = 600_000_000
ROOM_FOR_EACH_BYTE = 8  # The download, the unpacked program and the old one beside it.
_VERSION = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
_SUM = re.compile(r"([0-9a-f]{64})\s+\*?(\S+)", re.IGNORECASE)

UpdateState = Literal["none", "ready", "downloading", "closing"]
UpdateProblem = Literal["network", "damaged", "space", "worker", "other"]


class UpdateInfo(BaseModel):
    state: UpdateState
    version: str | None  # The new one.
    percent: int
    problem: UpdateProblem | None


class SearchProgram(Protocol):
    """The worker beside this app."""

    def start(self) -> None: ...
    def stop(self) -> bool: ...


class _Asset(BaseModel):
    name: str
    size: int = 0


class _Release(BaseModel):
    tag_name: str
    assets: list[_Asset] = []


class _FailedError(Exception):
    def __init__(self, problem: UpdateProblem) -> None:
        super().__init__(problem)
        self.problem = problem


class _StoppedError(Exception):
    """Dad closed the app. Nothing is installed."""


def numbers(version: str) -> tuple[int, ...] | None:
    """ "v0.11.0" gives (0, 11, 0). Anything else is not a version of this app."""
    found = _VERSION.fullmatch(version.strip())
    return tuple(int(part) for part in found.groups()) if found else None


def is_newer(version: str) -> bool:
    new, here = numbers(version), numbers(__version__)
    return new is not None and here is not None and new > here


def can_update() -> bool:
    """Only an installed Windows program can be replaced by the installer."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def start_installer(file: Path) -> None:
    # Without this, a packaged program treats the new one as a part of itself.
    settings = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    if sys.platform == "win32":
        # The installer must not load, and so lock, libraries of the version that it replaces.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(file), *OPTIONS], cwd=tempfile.gettempdir(), env=settings)
    log_event("installer_started")


@dataclass
class Installation:
    """The last thing that this version does, when its own files are closed."""

    file: Path
    sha256: str
    program: SearchProgram
    start: Callable[[Path], None] = start_installer

    def run(self) -> str:
        """Returns words only when something went wrong."""
        try:
            if sha256_file(self.file) != self.sha256:
                raise OSError("The file was changed")
            self.start(self.file)
        except OSError as error:
            log_event("installer_not_started", error=error)
            self.program.start()  # A search that was running goes on.
            return (
                "The new version could not be installed. Nothing was changed, and your data is "
                "safe. Open Job Helper again. In Settings, press Open the download page to install "
                "it yourself."
            )
        return ""


def _certificates() -> ssl.SSLContext:
    """Also what Windows trusts, because some antivirus programs read along."""
    context = httpx.create_ssl_context()
    context.load_default_certs()
    return context


class Updates:
    def __init__(
        self,
        settings: Settings,
        program: SearchProgram,
        folder: Path,
        *,
        changed: Callable[[], None],
        close_app: Callable[[], None],
        clock: Callable[[], datetime] = utc_now,
        transport: httpx.BaseTransport | None = None,
        start: Callable[[Path], None] = start_installer,
    ) -> None:
        self._settings = settings
        self._program = program
        self._folder = folder  # Only for the download, so it can be deleted as a whole.
        self._changed = changed
        self._close_app = close_app
        self._clock = clock
        self._transport = transport
        self._start = start
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tried_at: datetime | None = None
        self._newest = settings.read().update_version
        self._working: UpdateInfo | None = None
        self._problem: UpdateProblem | None = None
        self.last_step: Installation | None = None  # For ``main``, after the app has closed.

    # --- What the interface shows ---------------------------------------------------------

    def info(self) -> UpdateInfo:
        if self._working is not None:
            return self._working
        if not is_newer(self._newest):
            return UpdateInfo(state="none", version=None, percent=0, problem=None)
        version = self._newest.removeprefix("v")
        return UpdateInfo(state="ready", version=version, percent=0, problem=self._problem)

    # --- Looking --------------------------------------------------------------------------

    def look(self) -> None:
        """In the background, at most once a day. A failure is nothing that Dad must know."""
        with self._lock:
            if self._working is not None:
                return
            self._tidy()
        now = self._clock()
        saved = self._settings.read().update_checked_at
        if saved and timedelta(0) <= now - datetime.fromisoformat(saved) < LOOK_AFTER:
            return
        if self._tried_at is not None and now - self._tried_at < TRY_AGAIN_AFTER:
            return
        self._tried_at = now
        try:
            self._find_newest()
        except _FailedError as error:
            log_event("update_not_checked", code=error.problem)

    def look_now(self) -> UpdateInfo | None:
        """Dad pressed the button. ``None`` means that nobody answered."""
        if self._working is None:
            try:
                self._find_newest()
            except _FailedError as error:
                log_event("update_not_checked", code=error.problem)
                return None
            self._problem = None
        return self.info()

    def _find_newest(self) -> None:
        with self._client() as client:
            try:
                release = _Release.model_validate_json(self._text(client, LATEST))
            except ValidationError:
                raise _FailedError("other") from None
        names = {asset.name for asset in release.assets}
        # A release without the installer is still being made.
        is_complete = numbers(release.tag_name) is not None and {INSTALLER, SUMS} <= names
        newest = release.tag_name if is_complete else ""
        now = utc_text(self._clock())
        self._settings.write(update_checked_at=now, update_version=newest)
        if newest != self._newest:
            self._newest = newest
            self._changed()

    # --- Installing -----------------------------------------------------------------------

    def install(self) -> UpdateInfo:
        """Only after Dad pressed the button."""
        with self._lock:
            info = self.info()
            if info.state != "ready" or self._stop.is_set():
                return info
            self._problem = None
            self._working = info.model_copy(update={"state": "downloading", "problem": None})
            self._thread = threading.Thread(target=self._install, name="update", daemon=True)
        self._changed()
        self._thread.start()
        return self.info()

    def close(self) -> None:
        """Dad closes the app. A download ends, but a finished one is still installed."""
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(FINISH_SECONDS)

    def _install(self) -> None:
        problem: UpdateProblem | None = None
        is_program_closed = False
        try:
            self._find_newest()  # The one from yesterday may have been taken back.
            if is_newer(self._newest):
                step = self._download(self._newest)
                self._show("closing")
                if self._stop.wait(CLOSE_AFTER):
                    raise _StoppedError
                is_program_closed = True
                if not self._program.stop():
                    raise _FailedError("worker")
                self.last_step = step
                log_event("update_begins")
                self._close_app()
                return
        except _StoppedError:
            log_event("update_stopped")
        except _FailedError as error:
            problem = error.problem
        except Exception as error:  # The app goes on as before.
            log_event("update_failed", error=error)
            problem = "other"
        self.last_step = None
        if is_program_closed:
            self._program.start()  # It goes on with its search. Nothing happens if it is open.
        if problem:
            log_event("update_failed", code=problem)
        self._problem, self._working = problem, None
        self._changed()

    def _show(self, state: UpdateState, percent: int = 100) -> None:
        now = self._working
        if now is not None and (now.state, now.percent) != (state, percent):
            self._working = now.model_copy(update={"state": state, "percent": percent})
            self._changed()

    def _tidy(self) -> None:
        """What an earlier update left. The installer can still be open just after it."""
        if self._folder.exists():
            shutil.rmtree(self._folder, ignore_errors=True)

    # --- Downloading ----------------------------------------------------------------------

    def _download(self, tag: str) -> Installation:
        place = f"{DOWNLOADS}/{tag}"
        with self._client() as client:
            wanted = {
                found[2]: found[1].lower()
                for line in self._text(client, f"{place}/{SUMS}").splitlines()
                if (found := _SUM.fullmatch(line.strip()))
            }.get(INSTALLER)
            if wanted is None:
                raise _FailedError("other")
            self._tidy()
            target = self._folder / INSTALLER
            try:
                self._folder.mkdir(parents=True, exist_ok=True)
                found_sum = self._save(client, f"{place}/{INSTALLER}", target)
            except OSError as error:
                log_event("update_not_saved", error=error)
                raise _FailedError("space") from None
        if found_sum != wanted:
            target.unlink(missing_ok=True)
            raise _FailedError("damaged")
        return Installation(target, wanted, self._program, self._start)

    def _save(self, client: httpx.Client, address: str, target: Path) -> str:
        digest = hashlib.sha256()
        with self._get(client, address) as answer:
            length = answer.headers.get("Content-Length", "")
            size = int(length) if length.isdigit() else 0
            free = free_space(target.parent)
            if free is not None and free < size * ROOM_FOR_EACH_BYTE:
                raise _FailedError("space")
            done = 0
            with target.open("wb") as file:
                for piece in answer.iter_bytes(1024 * 256):
                    if self._stop.is_set():
                        raise _StoppedError
                    done += len(piece)
                    if done > MOST_BYTES:
                        raise _FailedError("other")
                    digest.update(piece)
                    file.write(piece)
                    if size:
                        self._show("downloading", min(done * 100 // size, 100) // 5 * 5)
        return digest.hexdigest()

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        options: dict[str, Any] = (
            {"transport": self._transport} if self._transport else {"verify": _certificates()}
        )
        try:
            with httpx.Client(
                timeout=httpx.Timeout(30, connect=10),
                headers={"User-Agent": "JobHelper", "Accept-Encoding": "identity"},
                **options,
            ) as client:
                yield client
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            log_event("update_no_answer", error=error)
            raise _FailedError("network") from None

    def _text(self, client: httpx.Client, address: str) -> str:
        with self._get(client, address) as answer:
            data = b""
            for piece in answer.iter_bytes():
                data += piece
                if len(data) > MOST_TEXT:
                    raise _FailedError("other")
        return data.decode("utf-8", "replace")

    @contextmanager
    def _get(self, client: httpx.Client, address: str) -> Iterator[httpx.Response]:
        """Follows GitHub to its own store and nowhere else."""
        url = first = httpx.URL(address)
        for _ in range(MOST_REDIRECTS):
            if url.scheme != "https" or not (url.host == first.host or url.host.endswith(_STORE)):
                raise _FailedError("other")
            with client.stream("GET", url) as answer:
                if answer.has_redirect_location:
                    url = url.join(answer.headers["Location"])
                    continue
                if not answer.is_success:
                    log_event("update_no_answer", status=answer.status_code)
                    raise _FailedError("network")
                yield answer
                return
        raise _FailedError("other")

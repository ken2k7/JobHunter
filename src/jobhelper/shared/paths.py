"""Windows-safe names, unique paths, safe writing and data folders (SPEC.md Section 7)."""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import sys
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

COMPANY_LIMIT = 40
ROLE_LIMIT = 60
PATH_LIMIT = 239  # "Under 240 characters", counted the way Windows does.

_FORBIDDEN = re.compile(r'[<>:"/\\|?*]')
_RESERVED = re.compile(
    r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])$",
    re.IGNORECASE,
)


class PathTooLongError(ValueError):
    """The chosen folder leaves no room for a readable file name."""


def path_length(value: Path | str) -> int:
    """Length in UTF-16 units, which is what the Windows limit counts."""
    return len(str(value).encode("utf-16-le", "surrogatepass")) // 2


def _cut(text: str, limit: int) -> str:
    """Shorten without splitting a character that needs two UTF-16 units."""
    while path_length(text) > limit:
        text = text[:-1]
    return text


def safe_name(text: str, limit: int, fallback: str = "Unnamed") -> str:
    """One folder or file name part that every Windows version accepts."""
    text = unicodedata.normalize("NFC", text)
    # Control, invisible formatting, private-use and unpaired surrogate characters.
    text = "".join(" " if unicodedata.category(c)[0] == "C" else c for c in text)
    text = _FORBIDDEN.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = _cut(text, limit).strip(" .")
    if not text:
        text = fallback
    if _RESERVED.match(text.split(".")[0].strip()):
        text = _cut(f"_{text}", limit).strip(" .")
    return text


def batch_folder_name(local_day: date, number: int) -> str:
    return f"{local_day.isoformat()} Batch {number:02d}"


def job_folder_name(position: int, company: str, role: str) -> str:
    company = safe_name(company, COMPANY_LIMIT, "Unknown company")
    role = safe_name(role, ROLE_LIMIT, "Unknown role")
    return f"{position:02d} - {company} - {role}"


def resume_file_stem(person: str, company: str) -> str:
    company = safe_name(company, COMPANY_LIMIT, "Unknown company")
    return f"Resume - {safe_name(person, 40, 'Resume')} - {company}"


def letter_file_stem(person: str, company: str) -> str:
    company = safe_name(company, COMPANY_LIMIT, "Unknown company")
    return f"Cover letter - {safe_name(person, 40, 'Letter')} - {company}"


def fit_name(folder: Path, stem: str, suffix: str = "", reserve: int = 0) -> str:
    """Shorten ``stem`` until the full path fits.

    ``reserve`` keeps room for things added later, such as " (2)" or files in a folder.
    """
    room = PATH_LIMIT - path_length(folder) - 1 - path_length(suffix) - reserve
    if room < 8:
        raise PathTooLongError(f"The folder path is too long: {path_length(folder)} characters")
    return _cut(stem, room).rstrip(" .") + suffix


def unique_path(folder: Path, stem: str, suffix: str = "", reserve: int = 0) -> Path:
    """A path that does not exist yet: "name", then "name (2)", "name (3)" and so on."""
    name = fit_name(folder, stem, suffix, reserve + 6)
    base = name[: len(name) - len(suffix)] if suffix else name
    candidate = folder / name
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = folder / f"{base} ({number}){suffix}"
        number += 1
    return candidate


def next_version_path(path: Path) -> tuple[Path, int]:
    """The next free " v2", " v3" name beside a file that Dad has edited."""
    base = re.sub(r" v\d+$", "", path.stem)
    number = 2
    while True:
        name = fit_name(path.parent, base, f" v{number}{path.suffix}")
        candidate = path.parent / name
        if not candidate.exists():
            return candidate, number
        number += 1


def is_inside(path: Path, folder: Path) -> bool:
    """True when ``path`` really is inside ``folder``, after following links."""
    return path.resolve().is_relative_to(folder.resolve())


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def was_edited(path: Path, original_sha256: str) -> bool:
    return sha256_file(path) != original_sha256


def write_atomic(target: Path, data: bytes) -> None:
    """Write beside the target, flush to disk, then rename into place.

    The temporary name starts with a dot and never matches a name that readers accept.
    """
    temporary = target.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


# --- Folders ------------------------------------------------------------------------------


def resource_folder(name: str) -> Path:
    """Read-only files shipped with the program: ``config``, ``fixtures`` or ``templates``."""
    packaged = getattr(sys, "_MEIPASS", None)  # Set by PyInstaller.
    root = Path(packaged) if packaged else Path(__file__).resolve().parents[3]
    return root / name


_FOLDER_IDS = {
    "documents": uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"),
    "local_app_data": uuid.UUID("{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"),
}


def _windows_known_folder(name: str) -> Path:
    """Ask Windows, because Documents is often moved into OneDrive."""
    if sys.platform != "win32":
        raise OSError("Known folders exist only on Windows")
    identifier = (ctypes.c_byte * 16).from_buffer_copy(_FOLDER_IDS[name].bytes_le)
    result = ctypes.c_wchar_p()
    code = ctypes.windll.shell32.SHGetKnownFolderPath(
        ctypes.byref(identifier), 0, None, ctypes.byref(result)
    )
    try:
        if code != 0 or not result.value:
            raise OSError(f"Windows could not find the {name} folder (code {code})")
        return Path(result.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(result)


def documents_folder() -> Path:
    if sys.platform == "win32":
        return _windows_known_folder("documents")
    return Path.home() / "Documents"


def local_data_folder() -> Path:
    if sys.platform == "win32":
        return _windows_known_folder("local_app_data")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


@dataclass(frozen=True)
class AppFolders:
    """Dad's laptop, Section 7.1. The database must never be in a synced folder (D7)."""

    data_root: Path
    files_root: Path

    @classmethod
    def default(cls) -> AppFolders:
        return cls(local_data_folder() / "JobHelper", documents_folder() / "Job Helper")

    @property
    def database(self) -> Path:
        return self.data_root / "data" / "jobhelper.db"

    @property
    def config(self) -> Path:
        return self.data_root / "config.toml"

    @property
    def claude_empty(self) -> Path:
        """Claude Code starts here, so it never sees a folder with Dad's files."""
        return self.data_root / "claude-empty"

    @property
    def logs(self) -> Path:
        return self.data_root / "logs"

    @property
    def jobs(self) -> Path:
        return self.files_root / "Jobs"

    @property
    def original_resume(self) -> Path:
        return self.files_root / "Original resume"

    @property
    def backups(self) -> Path:
        return self.files_root / "Backups"

    @property
    def tracker(self) -> Path:
        return self.files_root / "Job Tracker.xlsx"


@dataclass(frozen=True)
class WorkerFolders:
    """Helper's laptop, Section 7.2."""

    root: Path

    @classmethod
    def default(cls) -> WorkerFolders:
        return cls(local_data_folder() / "JobHelperWorker")

    @property
    def config(self) -> Path:
        return self.root / "config.toml"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def codex_empty(self) -> Path:
        return self.root / "codex-empty"

    @property
    def claude_empty(self) -> Path:
        return self.root / "claude-empty"

    @property
    def claude_connected(self) -> Path:
        """The app beside this worker leaves this empty file when Dad connected Claude."""
        return self.root / "claude-connected"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

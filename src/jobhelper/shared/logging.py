"""Logs events and error codes, never resume, posting, note or chat text (Section 19.3)."""

from __future__ import annotations

import logging
import re
import time
import traceback
from collections.abc import Iterator
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType

from jobhelper.shared.models import ContactDetails
from jobhelper.shared.privacy import redact

LOGGER_NAME = "jobhelper"
MAX_BYTES = 2_000_000
FILES_KEPT = 5
_CODE = re.compile(r"^[A-Za-z0-9_.:+-]{1,80}$")

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


class SafeFormatter(logging.Formatter):
    """Shows where an error happened, but not its message, which can quote private text."""

    converter = staticmethod(time.gmtime)

    def __init__(self) -> None:
        super().__init__("%(asctime)sZ %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S")
        self.contact: ContactDetails | None = None

    def formatException(self, ei: ExcInfo) -> str:
        kind, _, trace = ei
        frames = traceback.extract_tb(trace)
        places = [f"  {Path(f.filename).name}:{f.lineno} in {f.name}" for f in frames]
        return "\n".join([f"{kind.__name__ if kind else 'Error'} at", *places])

    def formatStack(self, stack_info: str) -> str:
        return ""

    def format(self, record: logging.LogRecord) -> str:
        record.exc_text = None  # Another handler may have cached an unsafe version.
        stamp, _, rest = super().format(record).partition(" ")
        return f"{stamp} {redact(rest, self.contact)}"


_formatter = SafeFormatter()


def set_private_details(contact: ContactDetails | None) -> None:
    """Also mask Dad's own details, in case one ever reaches a log line."""
    _formatter.contact = contact


def configure_logging(folder: Path, file_name: str) -> logging.Logger:
    folder.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    close_logging()
    handler = RotatingFileHandler(
        folder / file_name, maxBytes=MAX_BYTES, backupCount=FILES_KEPT - 1, encoding="utf-8"
    )
    handler.setFormatter(_formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def close_logging() -> None:
    """Lets go of the file, so that it can be deleted."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def read_log(folder: Path, file_name: str) -> Iterator[str]:
    """The lines of the newest two files, oldest first."""
    for path in (folder / f"{file_name}.1", folder / file_name):
        if path.is_file():
            yield from path.read_text(encoding="utf-8", errors="replace").splitlines()


def log_event(
    event: str,
    /,
    *,
    level: int = logging.INFO,
    error: BaseException | None = None,
    **fields: str | int | float | bool | None,
) -> None:
    """Write one event. Text values that are not short codes are replaced, not logged."""
    parts = [event if _CODE.match(event) else "invalid_event_code"]
    for name, value in fields.items():
        shown = value if not isinstance(value, str) or _CODE.match(value) else "(text not logged)"
        parts.append(f"{name}={shown}")
    logging.getLogger(LOGGER_NAME).log(level, " ".join(parts), exc_info=error)

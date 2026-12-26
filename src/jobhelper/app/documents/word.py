"""Microsoft Word, if this laptop has it: counts pages and makes PDFs (SPEC.md Section 14.3).

Each task starts a Word of its own without a window and closes it again, so documents that Dad
has open are never touched. Word can wait for an answer that nobody sees, so every task has a
time limit.
"""

from __future__ import annotations

import queue
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, Protocol

from jobhelper.shared.logging import log_event

SECONDS = 60.0
# Names from Word's object model.
_NO_ALERTS = 0  # wdAlertsNone
_NO_MACROS = 3  # msoAutomationSecurityForceDisable
_KEEP_FILE = 0  # wdDoNotSaveChanges
_PAGES = 2  # wdStatisticPages
_PDF = 17  # wdExportFormatPDF


class WordError(RuntimeError):
    """Word is missing, did not answer or refused. The message holds no document text."""


class WordProgram(Protocol):
    def is_installed(self) -> bool: ...

    def count_pages(self, document: Path) -> int: ...

    def save_pdf(self, document: Path, target: Path) -> None: ...


class MicrosoftWord:
    def __init__(self, seconds: float = SECONDS) -> None:
        self._seconds = seconds
        self._gave_up = False
        self._one_at_a_time = threading.Lock()

    def is_installed(self) -> bool:
        return not self._gave_up and _is_registered()

    def count_pages(self, document: Path) -> int:
        return int(self._with(document, lambda opened: opened.ComputeStatistics(_PAGES)))

    def save_pdf(self, document: Path, target: Path) -> None:
        def export(opened: Any) -> None:
            # Without opening it, for screens and print, all pages, with headings as bookmarks
            # and with the structure that screen readers use.
            opened.ExportAsFixedFormat(
                str(target), _PDF, False, 0, 0, 1, 1, 0, True, False, 1, True, True, False
            )

        self._with(document, export)

    def _with(self, document: Path, task: Callable[[Any], Any]) -> Any:
        """Runs in a thread of its own, because a Word that hangs would stop the whole app."""
        if not self.is_installed():
            raise WordError("not_installed")
        answers: queue.SimpleQueue[tuple[Any, str | None]] = queue.SimpleQueue()

        def run() -> None:
            try:
                answer = _open_and_run(document, task)
            except Exception as error:
                answers.put((None, type(error).__name__))
            else:
                answers.put((answer, None))

        with self._one_at_a_time:
            threading.Thread(target=run, name="word", daemon=True).start()
            try:
                answer, problem = answers.get(timeout=self._seconds)
            except queue.Empty:
                self._gave_up = True  # Otherwise more and more of them would hang.
                log_event("word_did_not_answer")
                raise WordError("no_answer") from None
        if problem is not None:
            log_event("word_failed", problem=problem)
            raise WordError(problem)
        return answer


def _is_registered() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


def _open_and_run(document: Path, task: Callable[[Any], Any]) -> Any:
    import pythoncom
    from win32com.client import DispatchEx

    pythoncom.CoInitialize()
    try:
        word = DispatchEx("Word.Application")  # Always a new one, never Dad's.
        try:
            word.Visible = False
            word.DisplayAlerts = _NO_ALERTS
            word.AutomationSecurity = _NO_MACROS
            # No questions about the format, read only, and not in Dad's list of recent files.
            opened = word.Documents.Open(str(document), False, True, False)
            try:
                return task(opened)
            finally:
                opened.Close(_KEEP_FILE)
                del opened
        finally:
            _leave(word)
            del word
    finally:
        pythoncom.CoUninitialize()


def _leave(word: Any) -> None:
    """Windows may have given this Word a document that Dad opened in the meantime."""
    with suppress(Exception):
        if word.Documents.Count:
            word.DisplayAlerts = -1  # wdAlertsAll
            word.Visible = True
        else:
            word.Quit(_KEEP_FILE)

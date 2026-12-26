"""How the app uses Microsoft Word. A pretend Word stands in for the real one."""

from __future__ import annotations

import sys
import threading
import types
from pathlib import Path
from typing import Any

import pytest

from jobhelper.app.documents import word
from jobhelper.app.documents.word import MicrosoftWord, WordError


class PretendDocument:
    def __init__(self, calls: list[Any], problem: Exception | None, wait: threading.Event | None):
        self._calls, self._problem, self._wait = calls, problem, wait

    def ComputeStatistics(self, kind: int) -> int:
        if self._wait is not None:
            self._wait.wait(10)
        if self._problem is not None:
            raise self._problem
        self._calls.append(("count", kind))
        return 2

    def ExportAsFixedFormat(self, target: str, kind: int, *options: Any) -> None:
        self._calls.append(("export", target, kind, options[0]))

    def Close(self, save: int) -> None:
        self._calls.append(("close", save))


class PretendWordProgram:
    def __init__(self, document: PretendDocument, calls: list[Any]) -> None:
        self.Visible: bool | None = None
        self.DisplayAlerts: int | None = None
        self.AutomationSecurity: int | None = None
        self.Documents = self
        self.Count = 0
        self._document, self._calls = document, calls

    def Open(self, path: str, *options: bool) -> PretendDocument:
        looks = (self.Visible, self.DisplayAlerts, self.AutomationSecurity)
        self._calls.append(("open", path, options, looks))
        return self._document

    def Quit(self, save: int) -> None:
        self._calls.append(("quit", save))


class Installed:
    """Puts a pretend Word where the Windows library would be."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[Any] = []
        self.problem: Exception | None = None
        self.wait: threading.Event | None = None
        self.others = 0
        self.program: PretendWordProgram | None = None
        com = types.ModuleType("pythoncom")
        com.CoInitialize = lambda: self.calls.append("start")  # type: ignore[attr-defined]
        com.CoUninitialize = lambda: self.calls.append("stop")  # type: ignore[attr-defined]
        client = types.ModuleType("win32com.client")
        client.DispatchEx = self._start  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "pythoncom", com)
        monkeypatch.setitem(sys.modules, "win32com", types.ModuleType("win32com"))
        monkeypatch.setitem(sys.modules, "win32com.client", client)
        monkeypatch.setattr(word, "_is_registered", lambda: True)

    def _start(self, name: str) -> PretendWordProgram:
        assert name == "Word.Application"
        document = PretendDocument(self.calls, self.problem, self.wait)
        self.program = PretendWordProgram(document, self.calls)
        self.program.Count = self.others
        return self.program


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> Installed:
    return Installed(monkeypatch)


def test_pages_are_counted_without_a_window_questions_or_macros(installed: Installed) -> None:
    file = Path("draft.docx")
    assert MicrosoftWord().count_pages(file) == 2
    assert installed.calls == [
        "start",
        # Read only, and not in the list of recent files.
        ("open", str(file), (False, True, False), (False, 0, 3)),
        ("count", 2),
        ("close", 0),
        ("quit", 0),
        "stop",
    ]


def test_a_pdf_is_saved_and_not_opened(installed: Installed) -> None:
    MicrosoftWord().save_pdf(Path("a.docx"), Path("a.pdf"))
    assert ("export", "a.pdf", 17, False) in installed.calls
    assert installed.calls[-3:] == [("close", 0), ("quit", 0), "stop"]


def test_word_is_closed_after_a_problem(installed: Installed) -> None:
    installed.problem = RuntimeError("Sam Rivera")
    program = MicrosoftWord()
    with pytest.raises(WordError, match=r"^RuntimeError$"):  # Without the message.
        program.count_pages(Path("a.docx"))
    assert installed.calls[-3:] == [("close", 0), ("quit", 0), "stop"]
    assert program.is_installed()


def test_a_word_that_hangs_is_given_up(installed: Installed) -> None:
    installed.wait = threading.Event()
    program = MicrosoftWord(seconds=0.05)
    try:
        with pytest.raises(WordError, match="no_answer"):
            program.count_pages(Path("a.docx"))
        assert not program.is_installed()
        with pytest.raises(WordError, match="not_installed"):
            program.count_pages(Path("a.docx"))
    finally:
        installed.wait.set()


def test_a_document_that_dad_opened_in_this_word_stays_open(installed: Installed) -> None:
    installed.others = 1
    assert MicrosoftWord().count_pages(Path("a.docx")) == 2
    assert ("quit", 0) not in installed.calls
    assert installed.program is not None
    assert installed.program.Visible


@pytest.mark.skipif(sys.platform == "win32", reason="This is about other computers")
def test_other_computers_have_no_word_for_this() -> None:
    assert not MicrosoftWord().is_installed()

"""The window of the worker, and what happens when the Helper closes it (Section 17.6)."""

from __future__ import annotations

import importlib
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jobhelper.shared.logging import log_event
from jobhelper.worker.instance import Instance
from jobhelper.worker.service import WorkerService
from jobhelper.worker.startup import StartWithWindows
from jobhelper.worker.window.bridge import Bridge, Endpoint
from jobhelper.worker.window.page import build_page
from jobhelper.worker.window.tray import NAME, Tray, start_tray

SIZE = (940, 820)
SMALLEST_SIZE = (560, 480)
BACKGROUND = "#F4F7F6"  # --canvas, so the window does not flash white while it loads.
WATCH_SECONDS = 0.5
QUIT_TEXT = (
    "A search is running. If you quit, it stops now. It continues from the same place next time."
)

TrayMaker = Callable[[Callable[[], None], Callable[[], None]], Tray | None]


def on_mac_quit(action: Callable[[], None]) -> None:
    """Cmd+Q ends the whole program at once, without coming back from ``run``."""
    foundation: Any = importlib.import_module("Foundation")  # Comes with pywebview on a Mac.
    foundation.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
        "NSApplicationWillTerminateNotification", None, None, lambda _: action()
    )


class WindowError(RuntimeError):
    """The window cannot open. The message is safe to show."""


class WorkerWindow:
    """``run`` returns when the worker should stop."""

    def __init__(
        self,
        service: WorkerService,
        instance: Instance,
        *,
        hidden: bool = False,
        make_tray: TrayMaker | None = None,
        startup: StartWithWindows | None = None,
    ) -> None:
        import webview

        self._webview = webview
        webview.settings["ALLOW_DOWNLOADS"] = False
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        try:
            # Reading them starts the toolkit, which sets ``renderer`` and fails without a screen.
            screens = list(webview.screens)
        except Exception as error:
            raise WindowError("Job Helper Worker could not open its window.") from error
        if sys.platform == "win32" and webview.renderer != "edgechromium":
            raise WindowError("Job Helper Worker needs Microsoft Edge WebView2. Install it first.")
        log_event("window_opens", screens=len(screens))
        self._service = service
        self._instance = instance
        self._minimized = self._leaving = self._must_quit = False
        self._told = ""
        self._closed = threading.Event()
        self._window: Any = None  # The icon can be clicked before the window is there.
        self._tray = (make_tray or start_tray)(self.show, self.leave)
        self.bridge = Bridge(
            service,
            self.choose_folder,
            startup or StartWithWindows(),
            has_tray=self._tray is not None,
        )
        try:
            window: Any = webview.create_window(
                NAME,
                html=build_page(),
                js_api=Endpoint(self.bridge),
                width=SIZE[0],
                height=SIZE[1],
                min_size=SMALLEST_SIZE,
                hidden=hidden and self._tray is not None,
                background_color=BACKGROUND,
                text_select=True,
                zoomable=True,
                localization={"global.quitConfirmation": QUIT_TEXT},
            )
        except Exception as error:
            self._remove_tray()  # Its thread would keep the program open.
            raise WindowError("Job Helper Worker could not open its window.") from error
        # pywebview returns answers with ``eval``, which the security policy of the page forbids.
        # The answer is a plain call, so it can also run directly.
        window.evaluate_js = window.run_js
        self._window = window
        window.events.closing += self._closing
        window.events.shown += self._shown
        window.events.minimized += lambda: self._set_minimized(True)
        window.events.restored += lambda: self._set_minimized(False)
        window.events.maximized += lambda: self._set_minimized(False)

    def run(self) -> None:
        """Blocks on the main thread."""
        if sys.platform == "darwin":
            on_mac_quit(self._service.stop)
        watcher = threading.Thread(target=self._watch, name="window-watcher", daemon=True)
        watcher.start()
        try:
            self._webview.start(private_mode=True, debug=False)
        finally:
            self._closed.set()
            self._remove_tray()
            watcher.join(5)

    def show(self) -> None:
        if self._window is None:
            return
        if self._minimized:
            self._window.restore()
        self._window.show()

    def leave(self) -> None:
        """Quit in the menu of the icon. ``_closing`` decides if there is a question first."""
        if self._window is None:
            return
        self._leaving = True
        if self._service.is_working and not self._must_quit:
            self.show()  # The question belongs to a window that can be seen.
        self._window.destroy()
        self._leaving = False  # Only matters when the Helper chose Cancel.

    def choose_folder(self) -> Path | None:
        chosen = self._window.create_file_dialog(self._webview.FileDialog.FOLDER)
        return Path(chosen[0]) if chosen else None

    # --- Events ---------------------------------------------------------------------------

    def _closing(self) -> bool:
        """``False`` keeps the program open."""
        if self._tray is not None and not self._leaving:
            self._window.hide()
            return False
        # The system's own question box. It works with a keyboard and a screen reader.
        self._window.confirm_close = self._service.is_working and not self._must_quit
        return True

    def _shown(self) -> None:
        native = self._window.native
        if sys.platform == "win32" and hasattr(native, "FormClosing"):
            native.FormClosing += self._windows_shuts_down

    def _windows_shuts_down(self, _: Any, event: Any) -> None:
        """Hiding instead of closing must not stop Windows from shutting down."""
        if str(event.CloseReason) == "WindowsShutDown":
            event.Cancel = False

    def _set_minimized(self, minimized: bool) -> None:
        self._minimized = minimized

    def _watch(self) -> None:
        while not self._closed.wait(WATCH_SECONDS):
            self.look()

    def look(self) -> None:
        """A second start wants this window, or the worker needs the Helper (Section 20)."""
        if self._instance.is_asked_to_quit():
            self._must_quit = True  # An update or the deletion of all data. Nobody can answer.
            self.leave()
            return
        if self._instance.is_asked_to_show():
            self.show()
        self._service.take_claude()
        now = self._service.snapshot
        problem = now["text"] if now["state"] == "problem" else ""
        if self._tray and problem and problem != self._told:
            self._tray.notify(problem)
        self._told = problem

    def _remove_tray(self) -> None:
        if self._tray is not None:
            self._tray.remove()
            self._tray = None

"""The desktop window: size, position and Windows dialogs (SPEC.md Section 17.3)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jobhelper.app.services.settings import WindowPlace
from jobhelper.shared.logging import log_event
from jobhelper.shared.running import has_terminal

TITLE = "Job Helper"
DEFAULT_SIZE = (1280, 820)
SMALLEST_SIZE = (960, 640)
CHAT_SIZE, SMALLEST_CHAT = (480, 720), (400, 520)
BACKGROUND = "#F4F7F6"  # --canvas, so the window does not flash white while it loads.
# This much of the title bar must be on a screen, or Dad could not move the window.
VISIBLE_WIDTH, VISIBLE_HEIGHT = 160, 40


class WindowError(RuntimeError):
    """The window cannot open. The message is safe to show."""


class Desktop(Protocol):
    """What the server may ask of the window."""

    def show(self) -> None: ...

    def choose_folder(self) -> Path | None: ...

    def notify(self, text: str) -> None: ...

    def open_chat(self, job_id: int, title: str, address: str) -> None: ...

    def keep_on_top(self, job_id: int, on: bool) -> bool: ...

    def close_chat(self, job_id: int) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class ScreenArea:
    x: int
    y: int
    width: int
    height: int


def _overlap(start: int, length: int, other_start: int, other_length: int) -> int:
    return min(start + length, other_start + other_length) - max(start, other_start)


def choose_place(saved: WindowPlace | None, screens: Sequence[ScreenArea]) -> WindowPlace | None:
    """The last place, or ``None`` when it is on a monitor that is no longer there."""
    if saved is None:
        return None
    for screen in screens:
        width = min(max(saved.width, SMALLEST_SIZE[0]), max(screen.width, SMALLEST_SIZE[0]))
        height = min(max(saved.height, SMALLEST_SIZE[1]), max(screen.height, SMALLEST_SIZE[1]))
        title_is_visible = (
            _overlap(saved.x, width, screen.x, screen.width) >= VISIBLE_WIDTH
            and _overlap(saved.y, VISIBLE_HEIGHT, screen.y, screen.height) >= VISIBLE_HEIGHT // 2
        )
        if title_is_visible:
            return WindowPlace(
                x=saved.x, y=saved.y, width=width, height=height, maximized=saved.maximized
            )
    return None


class PlaceKeeper:
    """Remembers the normal size and position, also while the window is maximized."""

    def __init__(self, place: WindowPlace | None) -> None:
        self._lock = threading.Lock()
        self.normal = place
        self.maximized = bool(place and place.maximized)
        self.minimized = False

    def seen(self, x: int, y: int, width: int, height: int) -> None:
        # Windows reports -32000 for a minimized window, sometimes before it says so.
        if self.maximized or self.minimized or x <= -30_000 or y <= -30_000:
            return
        with self._lock:
            self.normal = WindowPlace(x=x, y=y, width=width, height=height)

    def changed_state(self, *, maximized: bool = False, minimized: bool = False) -> None:
        with self._lock:
            # A minimized window opens as it was before.
            self.maximized = self.maximized if minimized else maximized
            self.minimized = minimized

    def result(self) -> WindowPlace | None:
        if self.normal is None:
            return None
        return self.normal.model_copy(update={"maximized": self.maximized})


class Notice:
    """A Windows notification, made with the toolkit that pywebview already uses.

    Its icon stays beside the clock until Dad opens the app, so a missed message is not lost.
    """

    def __init__(self, window: Any, open_app: Callable[[], None]) -> None:
        self._window = window
        self._open_app = open_app
        self._icon: Any = None

    def show(self, text: str) -> None:
        from System import Action  # The form's own thread must do this.

        self._window.native.BeginInvoke(Action(lambda: self._show(text)))

    def _show(self, text: str) -> None:
        from System.Drawing import SystemIcons
        from System.Windows.Forms import NotifyIcon, ToolTipIcon

        if self._icon is None:
            self._icon = NotifyIcon()
            self._icon.Icon = self._window.native.Icon or SystemIcons.Application
            self._icon.Text = TITLE
            self._icon.BalloonTipClicked += self._clicked
            self._icon.Click += self._clicked
        self._icon.Visible = True
        self._icon.ShowBalloonTip(10_000, TITLE, text, ToolTipIcon.Info)

    def _clicked(self, *_: Any) -> None:
        self._icon.Visible = False
        # Not on the form's thread, which would wait for itself.
        threading.Thread(target=self._open_app, name="notice", daemon=True).start()

    def remove(self) -> None:
        """Windows would keep showing the icon of an app that has stopped."""
        if self._icon is not None:
            self._icon.Dispose()
            self._icon = None


class DesktopWindow:
    """The main window. ``run`` returns when Dad closes it."""

    def __init__(self, address: str, place: WindowPlace | None) -> None:
        import webview

        self._webview = webview
        webview.settings["ALLOW_DOWNLOADS"] = False
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        try:
            screens = [ScreenArea(s.x, s.y, s.width, s.height) for s in webview.screens]
        except Exception as error:
            raise WindowError("Job Helper could not open its window.") from error
        if sys.platform == "win32" and webview.renderer != "edgechromium":
            raise WindowError("Job Helper needs Microsoft Edge WebView2. Please install it first.")
        place = choose_place(place, screens)
        self._keeper = PlaceKeeper(place)
        window = webview.create_window(
            TITLE,
            address,
            width=place.width if place else DEFAULT_SIZE[0],
            height=place.height if place else DEFAULT_SIZE[1],
            x=place.x if place else None,
            y=place.y if place else None,
            min_size=SMALLEST_SIZE,
            maximized=bool(place and place.maximized),
            background_color=BACKGROUND,
            text_select=True,
            zoomable=True,
        )
        if window is None:
            raise WindowError("Job Helper could not open its window.")
        self._window: Any = window
        self._notice = Notice(window, self.show)
        self._chats: dict[int, Any] = {}
        self._minimized_chats: set[int] = set()
        self._chat_lock = threading.Lock()
        self._connect_events()

    def _connect_events(self) -> None:
        events, keeper = self._window.events, self._keeper

        def look(*_: int) -> None:
            window = self._window
            keeper.seen(window.x, window.y, window.width, window.height)

        events.moved += look
        events.resized += look
        events.shown += lambda: look()
        events.maximized += lambda: keeper.changed_state(maximized=True)
        events.minimized += lambda: keeper.changed_state(minimized=True)
        events.restored += lambda: keeper.changed_state()
        events.closing += self._notice.remove
        # The app ends when the last window is gone, so the chats close with this one.
        events.closed += self._close_chats

    def run(self) -> WindowPlace | None:
        """Blocks on the main thread. Returns where the window was."""
        self._webview.start(private_mode=True, debug=False)
        return self._keeper.result()

    def show(self) -> None:
        if self._keeper.minimized:
            self._window.restore()
        self._window.show()

    def close(self) -> None:
        self._window.destroy()

    # --- One small window for each job (Section 18.1) -----------------------------------

    def open_chat(self, job_id: int, title: str, address: str) -> None:
        with self._chat_lock:
            window = self._chats.get(job_id)
            if window is None:
                self._chats[job_id] = self._new_chat(job_id, title, address)
                return
        if job_id in self._minimized_chats:
            window.restore()
        window.show()

    def _new_chat(self, job_id: int, title: str, address: str) -> Any:
        window = self._webview.create_window(
            title,
            address,
            width=CHAT_SIZE[0],
            height=CHAT_SIZE[1],
            min_size=SMALLEST_CHAT,
            background_color=BACKGROUND,
            text_select=True,
            zoomable=True,
        )
        if window is None:
            raise WindowError("Job Helper could not open the chat window.")

        def closed() -> None:
            self._chats.pop(job_id, None)
            self._minimized_chats.discard(job_id)

        window.events.closed += closed
        window.events.minimized += lambda: self._minimized_chats.add(job_id)
        window.events.restored += lambda: self._minimized_chats.discard(job_id)
        window.events.maximized += lambda: self._minimized_chats.discard(job_id)
        return window

    def keep_on_top(self, job_id: int, on: bool) -> bool:
        window = self._chats.get(job_id)
        if window is not None:
            window.on_top = on
        return window is not None

    def close_chat(self, job_id: int) -> None:
        window = self._chats.get(job_id)
        if window is not None:
            window.destroy()

    def _close_chats(self) -> None:
        for window in list(self._chats.values()):
            try:
                window.destroy()
            except Exception as error:  # It may be closing at this moment.
                log_event("chat_window_not_closed", error=error)

    def notify(self, text: str) -> None:
        if sys.platform != "win32":
            return
        try:
            self._notice.show(text)
        except Exception as error:  # The jobs screen shows the same words.
            log_event("notification_failed", error=error)

    def choose_folder(self) -> Path | None:
        chosen = self._window.create_file_dialog(self._webview.FileDialog.FOLDER)
        return Path(chosen[0]) if chosen else None


NO_VERSION = "0.0.0.0"  # noqa: S104 - What Edge writes after it was removed, not an address.


def has_webview() -> bool:
    """Windows 11 always has WebView2. On Windows 10 it can be missing."""
    if sys.platform != "win32":
        return True
    import winreg

    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    places = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{client}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{client}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\{client}"),
    )
    for root, path in places:
        with suppress(OSError), winreg.OpenKey(root, path) as key:
            if str(winreg.QueryValueEx(key, "pv")[0]) not in {"", NO_VERSION}:
                return True
    return False


def show_message(text: str) -> None:
    """For problems before the window is open. An installed app has no terminal."""
    log_event("start_message_shown")
    if sys.platform == "win32" and not has_terminal():
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)  # Information icon.
    else:
        sys.stderr.write(f"{text}\n")


def ask_yes_no(question: str) -> bool:
    """For the time before the window is open. Without an answer, nothing happens."""
    log_event("start_question_shown")
    if sys.platform == "win32":
        yes_no, warning, yes = 0x04, 0x30, 6
        return bool(
            ctypes.windll.user32.MessageBoxW(None, question, TITLE, yes_no | warning) == yes
        )
    if not sys.stdin.isatty():
        sys.stderr.write(f"{question}\n")
        return False
    return input(f"{question} [y/N] ").strip().casefold() in {"y", "yes"}


def open_path(path: Path) -> None:
    """Opens a file or folder of this app with the program that Dad normally uses."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - the path comes from the database, never from outside.
    else:  # The development computer.
        subprocess.run(["/usr/bin/open", str(path)], check=True)


def show_in_folder(path: Path) -> None:
    """Opens the folder with this file selected."""
    if sys.platform == "win32":
        windows = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        # It gives an error code even when all went well, so nobody waits for it.
        subprocess.Popen([windows / "explorer.exe", "/select,", str(path)])
    else:
        subprocess.run(["/usr/bin/open", "-R", str(path)], check=True)

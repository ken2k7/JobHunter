"""The icon beside the clock. Only Windows has it; on a Mac the window itself stays open."""

from __future__ import annotations

import sys
from collections.abc import Callable

from PIL import Image, ImageDraw

from jobhelper.shared.logging import log_event

NAME = "Job Helper Worker"


def draw_icon(size: int = 64) -> Image.Image:
    """A magnifying glass in the colour of the app (--primary)."""
    picture = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    unit = size / 16
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=3 * unit, fill="#0B6153")
    white, line = "#FFFFFF", round(1.6 * unit)
    draw.ellipse((3 * unit, 3 * unit, 10.5 * unit, 10.5 * unit), outline=white, width=line)
    draw.line((9.6 * unit, 9.6 * unit, 13 * unit, 13 * unit), fill=white, width=line)
    return picture


class Tray:
    def __init__(self, show: Callable[[], None], leave: Callable[[], None]) -> None:
        import pystray

        self._icon = pystray.Icon(
            "JobHelperWorker",
            draw_icon(),
            NAME,
            menu=pystray.Menu(
                pystray.MenuItem("Open", lambda: show(), default=True),
                pystray.MenuItem("Quit", lambda: leave()),
            ),
        )
        self._icon.run_detached()

    def notify(self, text: str) -> None:
        try:
            self._icon.notify(text, NAME)
        except Exception as error:  # The window shows the same words.
            log_event("notification_failed", error=error)

    def remove(self) -> None:
        """Windows would keep showing the icon of a program that has stopped."""
        self._icon.stop()


def start_tray(show: Callable[[], None], leave: Callable[[], None]) -> Tray | None:
    if sys.platform != "win32":
        return None
    try:
        return Tray(show, leave)
    except Exception as error:  # Without the icon, closing the window ends the worker.
        log_event("tray_failed", error=error)
        return None

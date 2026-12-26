"""Tells the interface what changed, so it can load it again (``GET /api/events``)."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator
from typing import Literal

from pydantic import BaseModel

Topic = Literal[
    "everything",  # Sent first, and when some events were missed.
    "session",
    "settings",
    "profile",
    "contact",
    "preferences",
    "employers",
    "requests",
    "batches",
    "jobs",
    "excel",
    "spend",
    "open",  # Show another screen, for example after a link was clicked.
]
WAITING_EVENTS = 100


class AppEvent(BaseModel):
    """Events hold no private data. The interface asks for the details with its token."""

    topic: Topic
    path: str | None = None  # Only for "open".


class EventHub:
    """Services publish from any thread. Each open window has its own queue."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: dict[asyncio.Queue[AppEvent | None], asyncio.AbstractEventLoop] = {}
        self._open_later: AppEvent | None = None

    def publish(self, topic: Topic, path: str | None = None) -> None:
        self._send(AppEvent(topic=topic, path=path))

    def close(self) -> None:
        """End every stream, so the server can stop."""
        self._send(None)

    @property
    def listeners(self) -> int:
        return len(self._listeners)

    def _send(self, event: AppEvent | None) -> None:
        with self._lock:
            listeners = list(self._listeners.items())
            if event and event.topic == "open" and not listeners:
                self._open_later = event  # The window is still loading.
        for queue, loop in listeners:
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._put, queue, event)

    @staticmethod
    def _put(queue: asyncio.Queue[AppEvent | None], event: AppEvent | None) -> None:
        if queue.full():
            # A stuck window must not use more and more memory. It loads everything later.
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(AppEvent(topic="everything"))
        queue.put_nowait(event)

    async def listen(self) -> AsyncGenerator[AppEvent]:
        queue: asyncio.Queue[AppEvent | None] = asyncio.Queue(WAITING_EVENTS)
        with self._lock:
            self._listeners[queue] = asyncio.get_running_loop()
            open_now, self._open_later = self._open_later, None
        try:
            yield AppEvent(topic="everything")
            if open_now is not None:
                yield open_now
            while (event := await queue.get()) is not None:
                yield event
        finally:
            with self._lock:
                del self._listeners[queue]

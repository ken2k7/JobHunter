"""Everything that the routes share."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import Depends, Request

from jobhelper.app.db.store import Database
from jobhelper.app.events import EventHub
from jobhelper.app.services.connection import Connection
from jobhelper.app.services.settings import Settings
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import AppFolders

Mode = Literal["dad", "standalone"]


@dataclass
class AppState:
    folders: AppFolders
    db: Database
    mode: Mode = "dad"
    sample_data: bool = False
    clock: Callable[[], datetime] = utc_now
    events: EventHub = field(default_factory=EventHub)
    settings: Settings = field(init=False)
    connection: Connection = field(init=False)

    def __post_init__(self) -> None:
        self.settings = Settings(self.db)
        self.connection = Connection(self.settings, self.clock)


def _state(request: Request) -> AppState:
    return cast(AppState, request.app.state.jobhelper)


State = Annotated[AppState, Depends(_state)]

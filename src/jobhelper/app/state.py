"""Everything that the routes share."""

from __future__ import annotations

import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, cast

from fastapi import Depends, Request

from jobhelper.app.bin import move_to_bin
from jobhelper.app.companion import Companion
from jobhelper.app.db.store import Database
from jobhelper.app.documents.word import MicrosoftWord, WordProgram
from jobhelper.app.events import EventHub
from jobhelper.app.services.batches import Batches
from jobhelper.app.services.changing import Changing
from jobhelper.app.services.chat import Chats
from jobhelper.app.services.chat_facts import ChatFacts
from jobhelper.app.services.chat_key import ChatKey, KeyStore
from jobhelper.app.services.claude import ClaudeAccount
from jobhelper.app.services.cleanup import Cleanup, Wipe
from jobhelper.app.services.connection import Connection
from jobhelper.app.services.contact import Contacts
from jobhelper.app.services.documents import Documents
from jobhelper.app.services.employers import Employers
from jobhelper.app.services.excel import Tracker
from jobhelper.app.services.files import Files
from jobhelper.app.services.jobs import Jobs
from jobhelper.app.services.layout import Layouts
from jobhelper.app.services.preferences import PreferenceStore
from jobhelper.app.services.profile import Profiles
from jobhelper.app.services.requests import Requests
from jobhelper.app.services.settings import Settings
from jobhelper.app.services.spend import Spending
from jobhelper.app.services.statuses import Statuses
from jobhelper.app.services.updates import Updates
from jobhelper.app.tour import open_tour
from jobhelper.app.windows import Desktop, open_path, show_in_folder
from jobhelper.shared.config import GeminiConfig
from jobhelper.shared.engines.base import AIEngine, ChatEngine
from jobhelper.shared.engines.claude import ClaudeCode
from jobhelper.shared.engines.mock import MockChatEngine, MockEngine
from jobhelper.shared.keys import GeminiKey
from jobhelper.shared.models import utc_now
from jobhelper.shared.paths import AppFolders
from jobhelper.shared.space import space_needed_mb

Mode = Literal["dad", "standalone"]


@dataclass
class AppState:
    folders: AppFolders
    db: Database
    mode: Mode = "dad"
    sample_data: bool = False
    own_exchange: Path | None = None  # This laptop also does the searching.
    companion: Companion | None = None  # The worker beside this app, if there is one.
    claude: ClaudeAccount | None = field(default=None, init=False)  # Only together with it.
    updates: Updates | None = field(default=None, init=False)  # Only for the installed program.
    clock: Callable[[], datetime] = utc_now
    gemini: GeminiConfig = field(default_factory=GeminiConfig)  # Models, prices and limits.
    events: EventHub = field(default_factory=EventHub)
    desktop: Desktop | None = None  # ``None`` when only a browser is used.
    address: Callable[[str], str] | None = None  # Where a screen is, once the server runs.
    open_tour: Callable[[], None] = open_tour
    open_link: Callable[[str], bool] = webbrowser.open  # Dad's normal browser.
    open_path: Callable[[Path], None] = open_path  # The program that Dad normally uses.
    show_in_folder: Callable[[Path], None] = show_in_folder
    move_to_bin: Callable[[Path], None] = move_to_bin
    close_app: Callable[[], None] | None = None  # Set while the app can close itself.
    wipe: Wipe | None = None  # Dad chose to delete everything, once the app is closed.
    key_store: KeyStore = field(default_factory=lambda: GeminiKey("JobHelper"))
    _sample_chat: ChatEngine = field(default_factory=MockChatEngine)
    _sample_writer: AIEngine = field(default_factory=MockEngine)
    word: WordProgram = field(default_factory=MicrosoftWord)
    settings: Settings = field(init=False)
    connection: Connection = field(init=False)
    contacts: Contacts = field(init=False)
    requests: Requests = field(init=False)
    profiles: Profiles = field(init=False)
    preferences: PreferenceStore = field(init=False)
    employers: Employers = field(init=False)
    layouts: Layouts = field(init=False)
    documents: Documents = field(init=False)
    files: Files = field(init=False)
    batches: Batches = field(init=False)
    jobs: Jobs = field(init=False)
    statuses: Statuses = field(init=False)
    tracker: Tracker = field(init=False)
    spending: Spending = field(init=False)
    chat_key: ChatKey = field(init=False)
    changing: Changing = field(init=False)
    chats: Chats = field(init=False)
    cleanup: Cleanup = field(init=False)

    def __post_init__(self) -> None:
        self.settings = Settings(self.db)
        self.connection = Connection(self.settings, self.clock, self.own_exchange)
        self.contacts = Contacts(self.db)
        self.requests = Requests(
            self.db, self.connection, self.contacts, self.events, self.space_needed_mb, self.clock
        )
        self.connection.paused_because = self.requests.paused_because
        self.layouts = Layouts(self.db, self.contacts, self.folders.original_resume)
        self.profiles = Profiles(
            self.db,
            self.contacts,
            self.requests,
            self.events,
            self.layouts,
            self.folders.original_resume,
            self.clock,
        )
        self.preferences = PreferenceStore(self.db, self.contacts)
        self.employers = Employers(
            self.db,
            self.contacts,
            self.profiles,
            self.preferences,
            self.requests,
            self.events,
            self.clock,
        )
        self.documents = Documents(self.contacts, self.layouts, self.clock)
        self.files = Files(
            self.db,
            self.contacts,
            self.documents,
            self.events,
            self.folders,
            self.word,
            self.open_path,
            self.show_in_folder,
            self.space_needed_mb,
            self.clock,
        )
        self.batches = Batches(
            self.db,
            self.contacts,
            self.profiles,
            self.preferences,
            self.employers,
            self.requests,
            self.files,
            self.events,
            self.notify,
            self.clock,
        )
        self.jobs = Jobs(self.db, self.folders.files_root, self.clock)
        self.statuses = Statuses(self.db)
        self.tracker = Tracker(
            self.db, self.jobs, self.statuses, self.events, self.folders.tracker, self.clock
        )

        self.spending = Spending(self.db, self.settings, self.gemini, self.clock)
        self.chat_key = ChatKey(self.key_store, self.spending)
        self.changing = Changing(
            self.contacts, self.preferences, self.files, self.documents, self.writing_engine
        )
        self.chats = Chats(
            self.db,
            self.contacts,
            self.files,
            ChatFacts(self.files, self.documents),
            self.changing,
            self.chat_engine,
            self.is_chat_connected,
            self.clock,
        )
        self.cleanup = Cleanup(
            self.db, self.folders, self.chats, self.connection, self.events, self.move_to_bin
        )

    def work_with(self, companion: Companion) -> ClaudeAccount:
        """This laptop also does the searching, so Dad connects his AI account here."""
        self.companion = companion
        self.claude = ClaudeAccount(
            ClaudeCode(self.folders.claude_empty),
            self.settings,
            changed=lambda: self.events.publish("session"),
            connected=companion.use_claude,
            paused_because=self.requests.paused_because,
            is_searching=lambda: self.connection.state() == "working",
            clock=self.clock,
        )
        return self.claude

    def update_with(self, companion: Companion) -> Updates:
        """The installer that everybody can download replaces both programs."""

        def close_app() -> None:
            if self.close_app is not None:
                self.close_app()

        self.updates = Updates(
            self.settings,
            companion,
            self.folders.data_root / "update",
            changed=lambda: self.events.publish("session"),
            close_app=close_app,
            clock=self.clock,
        )
        return self.updates

    def chat_engine(self) -> ChatEngine | None:
        """Sample data never calls a real AI."""
        if self.sample_data:
            return self._sample_chat
        return self.claude.chat() if self.claude else self.chat_key.engine()

    def writing_engine(self) -> AIEngine | None:
        """Changes resumes and letters when Dad asks for it in a chat."""
        if self.sample_data:
            return self._sample_writer
        return self.claude.writer() if self.claude else self.chat_key.writer()

    def is_chat_connected(self) -> bool:
        if self.sample_data:
            return True
        return self.claude.is_connected() if self.claude else self.chat_key.is_saved()

    def space_needed_mb(self) -> int:
        """0 while there is enough room for new files."""
        return space_needed_mb(self.folders.data_root, self.folders.files_root)

    def notify(self, text: str) -> None:
        """Only while the window is open. Otherwise the jobs screen says it at the next start."""
        if self.desktop is not None:
            self.desktop.notify(text)


def _state(request: Request) -> AppState:
    return cast(AppState, request.app.state.jobhelper)


State = Annotated[AppState, Depends(_state)]

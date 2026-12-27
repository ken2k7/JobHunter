"""Connects the chat to Gemini with the key of this laptop (SPEC.md Sections 12.4 and 19.3)."""

from __future__ import annotations

import asyncio
import threading
from typing import Protocol

from pydantic import BaseModel, SecretStr

from jobhelper.app.errors import ApiError
from jobhelper.app.services.spend import Spending
from jobhelper.shared.config import ConfigError
from jobhelper.shared.engines.base import AIEngine, ChatEngine, EngineError, EngineErrorCode
from jobhelper.shared.logging import log_event


class KeyStore(Protocol):
    def read(self) -> str | None: ...

    def save(self, key: str) -> None: ...

    def delete(self) -> None: ...


class ChatTest(BaseModel):
    ready: bool
    code: EngineErrorCode | None = None
    model_missing: bool = False  # The key works, but not for the chosen model.
    models: list[str] = []  # What this key can use and this app knows the price of.


class ChatKey:
    def __init__(self, store: KeyStore, spending: Spending) -> None:
        self._store = store
        self._spending = spending
        self._lock = threading.Lock()
        self._key: SecretStr | None = None
        self._looked = False

    def _read(self) -> SecretStr | None:
        """The password store is asked once. After that, the key stays in memory."""
        with self._lock:
            if not self._looked:
                try:
                    key = self._store.read()
                except ConfigError:
                    return None  # It may open later, so look again next time.
                self._key = SecretStr(key) if key else None
                self._looked = True
            return self._key

    def is_saved(self) -> bool:
        return self._read() is not None

    def save(self, key: SecretStr) -> None:
        try:
            self._store.save(key.get_secret_value())
        except ConfigError as error:
            raise ApiError("key_not_saved", str(error), status=422) from None
        self._look_again()

    def delete(self) -> None:
        try:
            self._store.delete()
        except ConfigError as error:
            raise ApiError("key_not_deleted", str(error), status=409) from None
        self._look_again()

    def _look_again(self) -> None:
        with self._lock:
            self._key, self._looked = None, False

    def engine(self) -> ChatEngine | None:
        key = self._read()
        if key is None:
            return None
        from jobhelper.shared.engines.gemini import GeminiChat  # Takes a moment to load.

        return GeminiChat(key.get_secret_value(), self._spending.model, self._spending.guard)

    def writer(self) -> AIEngine | None:
        """Changes resumes and letters. It counts for the same monthly limit."""
        key = self._read()
        if key is None:
            return None
        from jobhelper.shared.engines.gemini import GeminiEngine

        return GeminiEngine(key.get_secret_value(), self._spending.model, self._spending.guard)

    def test(self) -> ChatTest | None:
        """Only asks Google which models this key can use, which is free."""
        key = self._read()
        if key is None:
            return None
        from jobhelper.shared.engines.gemini import list_models

        try:
            found = asyncio.run(list_models(key.get_secret_value()))
        except EngineError as error:
            log_event("chat_test_failed", code=error.code)
            return ChatTest(ready=False, code=error.code)
        model = self._spending.model.removeprefix("models/")
        if model in found:
            return ChatTest(ready=True)
        log_event("chat_model_missing", model=model)
        known = [name for name in self._spending.models if name in found]
        return ChatTest(ready=False, code="unknown", model_missing=True, models=known)

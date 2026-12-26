"""A Gemini key in the password store of this computer (SPEC.md Section 19.3).

Windows Credential Manager or the macOS Keychain. The key is never shown again, never logged
and never written to a file. Each program has its own entry.
"""

from __future__ import annotations

import re

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from jobhelper.shared.config import ConfigError
from jobhelper.shared.logging import log_event

USER = "gemini"
_KEY = re.compile(r"[!-~]{20,200}")  # Letters, digits and signs, without spaces.


class GeminiKey:
    def __init__(self, service: str) -> None:
        self._service = service

    def read(self) -> str | None:
        """Only for the Gemini engine."""
        try:
            return keyring.get_password(self._service, USER)
        except KeyringError as error:
            log_event("key_not_read", error=error)
            raise ConfigError("The password store of this computer did not open.") from None

    def save(self, key: str) -> None:
        key = key.strip()
        if not _KEY.fullmatch(key):
            raise ConfigError("This is not a complete Gemini key. Copy it again.")
        try:
            keyring.set_password(self._service, USER, key)
        except KeyringError as error:
            log_event("key_not_saved", error=error)
            raise ConfigError("The key could not be saved in the password store.") from None
        log_event("gemini_key_saved")

    def delete(self) -> None:
        try:
            keyring.delete_password(self._service, USER)
        except PasswordDeleteError:
            return  # There was no key.
        except KeyringError as error:
            log_event("key_not_deleted", error=error)
            raise ConfigError("The key could not be removed from the password store.") from None
        log_event("gemini_key_deleted")

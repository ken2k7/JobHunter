"""The worker's Gemini key. It stays in the password store of this computer (Section 19.3).

Windows Credential Manager or the macOS Keychain. The key is never shown again, never logged
and never written to a file.
"""

from __future__ import annotations

import re

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from jobhelper.shared.config import ConfigError
from jobhelper.shared.logging import log_event

SERVICE, USER = "JobHelperWorker", "gemini"
_KEY = re.compile(r"[!-~]{20,200}")  # Letters, digits and signs, without spaces.


def read_gemini_key() -> str | None:
    """Only for the Gemini engine."""
    try:
        return keyring.get_password(SERVICE, USER)
    except KeyringError as error:
        log_event("key_not_read", error=error)
        raise ConfigError("The password store of this computer did not open.") from None


def has_gemini_key() -> bool:
    return bool(read_gemini_key())


def save_gemini_key(key: str) -> None:
    key = key.strip()
    if not _KEY.fullmatch(key):
        raise ConfigError("This is not a complete Gemini key. Copy it again.")
    try:
        keyring.set_password(SERVICE, USER, key)
    except KeyringError as error:
        log_event("key_not_saved", error=error)
        raise ConfigError("The key could not be saved in the password store.") from None
    log_event("gemini_key_saved")


def delete_gemini_key() -> None:
    try:
        keyring.delete_password(SERVICE, USER)
    except PasswordDeleteError:
        return  # There was no key.
    except KeyringError as error:
        log_event("key_not_deleted", error=error)
        raise ConfigError("The key could not be removed from the password store.") from None
    log_event("gemini_key_deleted")

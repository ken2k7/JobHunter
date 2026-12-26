"""The worker's own Gemini key, only for Gemini as the backup research engine."""

from __future__ import annotations

from jobhelper.shared.keys import USER as USER
from jobhelper.shared.keys import GeminiKey

SERVICE = "JobHelperWorker"
_key = GeminiKey(SERVICE)
read_gemini_key = _key.read
save_gemini_key = _key.save
delete_gemini_key = _key.delete


def has_gemini_key() -> bool:
    return bool(read_gemini_key())

"""What the page may ask for. Every action has a fixed name and checks its own value."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from jobhelper.shared.config import ConfigError
from jobhelper.shared.logging import log_event
from jobhelper.worker.checks import check_folder
from jobhelper.worker.keys import delete_gemini_key, has_gemini_key, save_gemini_key
from jobhelper.worker.service import WorkerService
from jobhelper.worker.settings import change_from_window
from jobhelper.worker.startup import StartWithWindows

Answer = dict[str, Any]

# Names for the switches. An entry without a name here is shown as it is in the settings file.
NAMES = {
    "boards": {
        "linkedin": "LinkedIn",
        "indeed": "Indeed",
        "bayt": "Bayt (Gulf countries, Egypt, Jordan and Lebanon)",
        "naukri": "Naukri (India)",
        "seek": "SEEK (Australia and New Zealand)",
        "hellowork": "HelloWork (France)",
        "bdjobs": "Bdjobs (Bangladesh)",
        "zip_recruiter": "ZipRecruiter (United States and Canada)",
    },
    "adapters": {
        "greenhouse": "Greenhouse",
        "lever": "Lever",
        "ashby": "Ashby",
        "recruitee": "Recruitee",
        "workable": "Workable",
        "smartrecruiters": "SmartRecruiters (not checked yet)",
        "workday": "Workday (not checked yet)",
        "oracle": "Oracle (not checked yet)",
        "successfactors": "SuccessFactors (not checked yet)",
        "generic": "All other company websites",
    },
    "sources": {
        "employers": "Check the companies on Dad's list",
        "web_research": "Look for more jobs with AI web search",
        "linkedin_descriptions": "Read the full text of LinkedIn jobs (more requests)",
    },
}


class Bridge:
    def __init__(
        self,
        service: WorkerService,
        choose_folder: Callable[[], Path | None],
        startup: StartWithWindows,
        *,
        has_tray: bool,
    ) -> None:
        self._service = service
        self._choose_folder = choose_folder
        self._startup = startup
        self._has_tray = has_tray
        self._key_saved: bool | None = None  # Asked only when Gemini is chosen.
        self._actions: dict[str, Callable[[Any], Answer | None]] = {
            "names": lambda _: {"names": NAMES},
            "look": lambda _: None,
            "pause": lambda on: service.pause(_switch(on)),
            "cancel": lambda request_id: service.cancel(_text(request_id)),
            "retry": lambda _: service.retry(),
            "start": lambda request_id: service.start_request(_text(request_id)),
            "save": self._save,
            "folder": self._folder,
            "test": lambda _: _checks(service.test()),
            "save_key": self._save_key,
            "delete_key": self._delete_key,
            "with_windows": self._with_windows,
        }

    @property
    def actions(self) -> frozenset[str]:
        return frozenset(self._actions)

    def call(self, name: str, value: Any = None) -> Answer:
        """Always gives an answer that the page can show. It never repeats a value."""
        try:
            action = self._actions.get(name)
            if action is None:
                raise ConfigError("This is not possible.")
            answer = action(value) or {}
        except ConfigError as error:
            return {"ok": False, "message": str(error), "now": self._now()}
        except Exception as error:
            log_event("window_action_failed", action=name, error=error)
            text = "This did not work. The log of the worker says why."
            return {"ok": False, "message": text, "now": self._now()}
        return {"ok": True, **answer, "now": self._now()}

    def _now(self) -> Answer:
        return {
            **self._service.snapshot,
            "key_saved": self._has_key(),
            "has_tray": self._has_tray,
            "with_windows": self._startup.is_on() if self._startup.available else None,
        }

    # --- Actions with more than one step --------------------------------------------------

    def _save(self, value: Any) -> None:
        if not isinstance(value, dict) or not isinstance(value.get("name"), str):
            raise ConfigError("This setting cannot be changed here.")
        self._service.save(change_from_window(value["name"], value.get("value")))

    def _folder(self, _: Any) -> Answer:
        """The page can only open the dialog. It can never send a path."""
        folder = self._choose_folder()
        if folder is None:
            return {}
        if folder.resolve().is_relative_to(self._service.folders.root.resolve()):
            raise ConfigError("This folder belongs to the worker itself. Choose the shared one.")
        self._service.save({"exchange_folder": str(folder)})
        return _checks(check_folder(self._service.config))

    def _has_key(self) -> bool | None:
        if self._key_saved is None and self._service.config.engine.name == "gemini":
            try:
                self._key_saved = has_gemini_key()
            except ConfigError:
                self._key_saved = False
        return self._key_saved

    def _save_key(self, key: Any) -> None:
        save_gemini_key(_text(key))
        self._key_saved = True
        self._service.retry()

    def _delete_key(self, _: Any) -> None:
        delete_gemini_key()
        self._key_saved = False

    def _with_windows(self, on: Any) -> None:
        self._startup.turn(_switch(on))


class Endpoint:
    """The only object that pywebview gets. Its leading underscore matters: pywebview would make
    JavaScript functions for other names with ``eval``, which the security policy forbids.
    """

    def __init__(self, bridge: Bridge) -> None:
        self._call = bridge.call


def _checks(checks: list[Any]) -> Answer:
    return {"checks": [asdict(check) for check in checks]}


def _switch(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ConfigError("This is not possible.")
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise ConfigError("This is not possible.")
    return value

"""Shared test setup. Automated tests must never touch the internet."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.engines import claude
from tests.claude_tools import PretendClaude

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to reach anything except this computer."""


def _check(address: Any) -> None:
    if isinstance(address, tuple) and address[0] not in _LOOPBACK:
        raise NetworkBlockedError(f"Tests may not connect to {address[0]!r}")


@pytest.fixture(autouse=True)
def block_internet(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def connect(self: socket.socket, address: Any) -> None:
        _check(address)
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        _check(address)
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is not None:
            _check((host.decode() if isinstance(host, bytes) else host,))
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """This computer may have a real Claude Code. Tests must never find it or its sign-in."""
    monkeypatch.setenv(claude.INSTEAD, json.dumps([str(tmp_path / "no-claude")]))
    monkeypatch.setattr(claude, "FIND_AGAIN_SECONDS", 0)


@pytest.fixture
def pretend_claude(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, no_real_claude: None
) -> PretendClaude:
    pretend = PretendClaude(tmp_path / "pretend claude")
    monkeypatch.setenv(claude.INSTEAD, pretend.command)
    return pretend

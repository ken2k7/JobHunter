from __future__ import annotations

import socket

import pytest

from jobhelper import __version__
from jobhelper.app.main import main as app_main
from jobhelper.worker.main import main as worker_main


@pytest.mark.parametrize("entry_point", [app_main, worker_main])
def test_entry_points_report_the_version(entry_point, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        entry_point(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out.strip() == __version__


def test_tests_cannot_reach_the_internet() -> None:
    with pytest.raises(RuntimeError, match="may not connect"):
        socket.create_connection(("example.com", 443), timeout=1)
    with socket.socket() as plain, pytest.raises(RuntimeError, match="may not connect"):
        plain.connect(("93.184.216.34", 443))

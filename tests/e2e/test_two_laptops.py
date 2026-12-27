"""Dad's app and the worker as two programs that share only a folder (SPEC.md Section 9)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from jobhelper.shared.logging import set_private_details
from tests.e2e.tools import ROOT, running, running_worker, until
from tests.integration.app_tools import running_app

SAMPLES = ROOT / "fixtures" / "sample_person"


def sample(name: str) -> dict[str, object]:
    loaded: dict[str, object] = json.loads((SAMPLES / f"{name}.json").read_text("utf-8"))
    return loaded


def set_up(data: Path, exchange: Path) -> None:
    with running_app(data) as app:
        app.state.connection.choose(exchange)
        app.client.put("/api/contact", json=sample("contact"))
        app.client.put("/api/profile/draft", json=sample("profile"))
        assert app.client.post("/api/profile/approve").is_success
        assert app.client.put("/api/preferences", json=sample("preferences")).is_success
        for employer in json.loads((SAMPLES / "employers.json").read_text("utf-8")):
            body = {"name": employer["name"], "careers_url": employer["careers_url"] or ""}
            assert app.client.post("/api/employers", json=body).is_success
        assert app.client.put("/api/settings", json={"setup_complete": True}).is_success
    set_private_details(None)


def everything_in(exchange: Path) -> str:
    texts = [p.read_text("utf-8") for p in exchange.rglob("*.json")]
    for path in exchange.rglob("*.zip"):
        with zipfile.ZipFile(path) as package:
            texts += [package.read(name).decode("utf-8") for name in package.namelist()]
    return "\n".join(texts).casefold()


def test_a_search_goes_to_the_other_laptop_and_back() -> None:
    with TemporaryDirectory(prefix="jh", ignore_cleanup_errors=True) as folder:
        root, exchange = Path(folder), Path(folder) / "shared"
        exchange.mkdir()
        set_up(root / "dad", exchange)
        with running(root / "dad") as program:
            origin, _, token = program.address.partition("/#token=")
            headers = {"Authorization": f"Bearer {token}"}
            with httpx.Client(base_url=origin, headers=headers, timeout=20) as api:
                assert api.get("/api/session").json()["mode"] == "dad"
                assert api.post(
                    "/api/batches", json={}
                ).is_success  # The other laptop is still off.
                assert api.get("/api/jobs").json()["matching"] == 0
                with running_worker(root / "worker", exchange):
                    until(
                        lambda: api.get("/api/jobs").json()["matching"] == 8,
                        seconds=60,
                        what="the search",
                    )
                    shared = everything_in(exchange)
                resumes = until(
                    lambda: (
                        (found := list(program.files.rglob("Resume - *.docx"))) and len(found) == 8
                    ),
                    what="making the resumes",
                )
                assert resumes
            assert program.problems() == ""
        contact = sample("contact")
        del contact["city_country"]  # Also the place of the jobs.
        private = [value for value in contact.values() if isinstance(value, str) and value]
        assert len(private) == 5
        assert not [value for value in [*private, "rivera"] if value.casefold() in shared]

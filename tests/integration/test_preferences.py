"""Preferences and companies to check (SPEC.md Sections 9.3, 9.4 and 17.6)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from jobhelper.shared.config import load_worker_config
from jobhelper.shared.logging import set_private_details
from jobhelper.shared.paths import WorkerFolders
from jobhelper.worker.main import make_worker
from tests.integration.app_tools import AppUnderTest, running_app

SAMPLES = Path("fixtures/sample_person")
CONTACT, PROFILE, PREFERENCES = (
    json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))
    for name in ("contact", "profile", "preferences")
)


@pytest.fixture
def app(tmp_path: Path) -> Iterator[AppUnderTest]:
    with running_app(tmp_path) as made:
        made.connect_folder()
        yield made
    set_private_details(None)


def approve_profile(app: AppUnderTest) -> None:
    app.client.put("/api/contact", json=CONTACT)
    app.client.put("/api/profile/draft", json=PROFILE)
    assert app.client.post("/api/profile/approve").status_code == 200


def add(app: AppUnderTest, name: str = "Example Logistics", url: str = "") -> Any:
    return app.client.post("/api/employers", json={"name": name, "careers_url": url})


def names(answer: Any) -> list[str]:
    return [employer["name"] for employer in answer.json()["employers"]]


# --- Preferences ---


def test_preferences_persist_after_a_restart(tmp_path: Path) -> None:
    with running_app(tmp_path) as app:
        assert app.client.get("/api/preferences").json() == {"preferences": None}
        saved = app.client.put("/api/preferences", json=PREFERENCES)
        assert saved.json()["preferences"] == PREFERENCES
    with running_app(tmp_path) as app:
        assert app.client.get("/api/preferences").json()["preferences"] == PREFERENCES


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ({"target_roles": []}, "target_roles"),
        ({"target_roles": [" "]}, "target_roles.0"),
        ({"locations": []}, "locations"),
        ({"locations": [{"country": "", "cities": []}]}, "locations.0.country"),
        ({"batch_size": 12}, "batch_size"),
        ({"posted_within_days": 0}, "posted_within_days"),
        ({"minimum_salary": {"amount": -1}}, "minimum_salary.amount"),
        ({"minimum_salary": {"currency": "riyal"}}, "minimum_salary.currency"),
        ({"work_types": ["sometimes"]}, "work_types.0"),
        ({"favourite_color": "green"}, "favourite_color"),
    ],
)
def test_wrong_preferences_are_named_and_not_saved(
    app: AppUnderTest, change: dict[str, Any], path: str
) -> None:
    app.client.put("/api/preferences", json=PREFERENCES)
    answer = app.client.put("/api/preferences", json=PREFERENCES | change)
    assert answer.status_code == 422
    assert [f["path"] for f in answer.json()["error"]["fields"]] == [path]
    assert app.client.get("/api/preferences").json()["preferences"] == PREFERENCES


def test_contact_details_in_preferences_are_stopped_at_once(app: AppUnderTest) -> None:
    app.client.put("/api/contact", json=CONTACT)
    change = {"work_authorization": "Ask Sam Rivera about the permit"}
    answer = app.client.put("/api/preferences", json=PREFERENCES | change)
    assert answer.json()["error"]["fields"] == [{"path": "work_authorization", "problem": "name"}]
    assert app.client.get("/api/preferences").json()["preferences"] is None


# --- Companies ---


def test_a_company_needs_only_a_name(app: AppUnderTest) -> None:
    [employer] = add(app).json()["employers"]
    assert (employer["name"], employer["careers_url"]) == ("Example Logistics", None)
    assert (employer["source"], employer["enabled"]) == ("dad", True)


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("example.com/jobs", "https://example.com/jobs"),
        ("  http://example.com ", "http://example.com"),
        ("www.example.com.qa", "https://www.example.com.qa"),
        ("", None),
    ],
)
def test_a_typed_address_is_completed(app: AppUnderTest, typed: str, saved: str | None) -> None:
    assert add(app, url=typed).json()["employers"][0]["careers_url"] == saved


@pytest.mark.parametrize(
    "typed",
    [
        "not a link",
        "careers",
        "javascript:alert(1)",
        "file:///c:/x",
        "ftp://example.com",
        "https://",
    ],
)
def test_a_wrong_address_is_refused(app: AppUnderTest, typed: str) -> None:
    answer = add(app, url=typed)
    assert answer.status_code == 422
    assert answer.json()["error"]["fields"] == [{"path": "careers_url", "problem": "not_a_link"}]
    assert app.client.get("/api/employers").json()["employers"] == []


def test_the_same_company_is_not_added_twice(app: AppUnderTest) -> None:
    first = add(app).json()["employers"][0]
    second = add(app, "EXAMPLE  logistics.")
    assert (second.status_code, second.json()["error"]["code"]) == (409, "duplicate")
    other = next(e for e in add(app, "Other").json()["employers"] if e["name"] == "Other")
    renamed = app.client.patch(f"/api/employers/{other['id']}", json={"name": first["name"]})
    assert renamed.status_code == 409
    # A new spelling of its own name is fine.
    own = app.client.patch(f"/api/employers/{first['id']}", json={"name": "EXAMPLE Logistics"})
    assert names(own) == ["EXAMPLE Logistics", "Other"]


def test_a_new_careers_page_forgets_the_old_result(app: AppUnderTest) -> None:
    employer_id = add(app, url="old.example.com").json()["employers"][0]["id"]
    with app.state.db.writing() as connection:
        connection.execute(
            "UPDATE employers SET adapter = 'lever', adapter_config_json = '{\"site\": \"x\"}', "
            "last_result = 'needs_manual_check', last_checked_at = '2026-12-24T10:00:00Z'"
        )
    address = f"/api/employers/{employer_id}"
    off = app.client.patch(address, json={"enabled": False}).json()["employers"][0]
    assert (off["enabled"], off["last_result"]) == (False, "needs_manual_check")
    same = app.client.patch(address, json={"careers_url": "https://old.example.com"})
    assert same.json()["employers"][0]["adapter_config"] == {"site": "x"}
    new = app.client.patch(address, json={"careers_url": "new.example.com"}).json()["employers"][0]
    assert new["careers_url"] == "https://new.example.com"
    assert (new["adapter"], new["adapter_config"]) == (None, {})
    assert (new["last_result"], new["last_checked_at"]) == (None, None)
    assert not new["enabled"]


def test_removing_a_company(app: AppUnderTest) -> None:
    employer_id = add(app).json()["employers"][0]["id"]
    assert app.client.delete(f"/api/employers/{employer_id}").json()["employers"] == []
    assert app.client.delete(f"/api/employers/{employer_id}").status_code == 404
    assert app.client.patch("/api/employers/nothing", json={"enabled": True}).status_code == 404


# --- Finding companies ---


def test_finding_companies_needs_a_profile_and_preferences(app: AppUnderTest) -> None:
    answer = app.client.post("/api/employers/find")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "no_approved_profile")
    approve_profile(app)
    answer = app.client.post("/api/employers/find")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "no_preferences")
    assert not (app.root / "exchange" / "requests").exists()


async def test_a_found_list_is_added_beside_dads_own_companies(app: AppUnderTest) -> None:
    folders = WorkerFolders(app.root / "worker")
    changes = {
        "exchange_folder": str(app.root / "exchange"),
        "engine": {"name": "mock", "scenario": "success"},
    }
    worker = make_worker(load_worker_config(folders.config, changes), folders)
    approve_profile(app)
    app.client.put("/api/preferences", json=PREFERENCES)
    add(app, "SAMPLE STORES")
    mine = app.client.get("/api/employers").json()["employers"][0]
    app.client.patch(f"/api/employers/{mine['id']}", json={"enabled": False})

    info = app.client.post("/api/employers/find").json()
    assert (info["request"]["type"], info["request"]["state"]) == ("employer_list", "queued")
    [sent] = (app.root / "exchange" / "requests").iterdir()
    payload = json.loads(sent.read_text("utf-8"))["payload"]
    assert payload["known_employers"] == ["SAMPLE STORES"]
    assert await worker.run_next()
    app.state.requests.poll()

    info = app.client.get("/api/employers").json()
    assert info["request"]["state"] == "imported"
    found = {employer["name"]: employer for employer in info["employers"]}
    assert len(found) > 2
    assert "Sample Stores" not in found
    assert (found["SAMPLE STORES"]["source"], found["SAMPLE STORES"]["enabled"]) == ("dad", False)
    assert found["Example Logistics"]["source"] == "ai"
    assert found["Example Logistics"]["enabled"]

    app.state.requests.poll()
    assert app.client.get("/api/employers").json() == info

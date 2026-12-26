"""The job list, Dad's changes, and statuses (SPEC.md Sections 10.3, 16 and 17.4)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from jobhelper.app.tour import fill_tour
from jobhelper.shared.logging import set_private_details
from tests.integration.app_tools import AppUnderTest, running_app


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def app(tmp_path: Path, clock: Clock) -> Iterator[AppUnderTest]:
    with running_app(tmp_path, clock=clock) as made:
        fill_tour(made.state)
        yield made
    set_private_details(None)


def listed(app: AppUnderTest, query: str = "") -> dict[str, Any]:
    answer = app.client.get(f"/api/jobs{query}")
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


def companies(app: AppUnderTest, query: str = "") -> list[str]:
    return [job["company"] for job in listed(app, query)["jobs"]]


def details(app: AppUnderTest, job_id: int = 1) -> dict[str, Any]:
    job: dict[str, Any] = app.client.get(f"/api/jobs/{job_id}").json()
    return job


def change(app: AppUnderTest, job_id: int = 1, **fields: Any) -> Any:
    fields = {"updated_at": details(app, job_id)["updated_at"]} | fields
    return app.client.patch(f"/api/jobs/{job_id}", json=fields)


def add_jobs(app: AppUnderTest, count: int, start: int = 0, **values: Any) -> None:
    """Copies of the first job, with other names."""
    with app.state.db.writing() as connection:
        columns = [
            row["name"]
            for row in connection.execute("PRAGMA table_info(jobs)")
            if row["name"] != "id"
        ]
        first = dict(connection.execute("SELECT * FROM jobs WHERE id = 1").fetchone())
        for number in range(start, start + count):
            row = {name: first[name] for name in columns} | {
                "position": 100 + number,
                "fingerprint": f"copy-{number}",
                "company": f"Copy {number:03d}",
                **values,
            }
            connection.execute(
                f"INSERT INTO jobs ({', '.join(columns)}) "
                f"VALUES ({', '.join(f':{name}' for name in columns)})",
                row,
            )


# --- The list ---


def test_the_best_jobs_that_need_something_come_first(app: AppUnderTest) -> None:
    before = listed(app)
    assert [job["fit_label"] for job in before["jobs"]] == ["strong"] * 4 + ["good"] * 3 + [
        "stretch"
    ]
    assert before["counts"] == {"to_apply": 8}
    assert (before["matching"], before["next_offset"]) == (8, None)
    first, second, third = (job["id"] for job in before["jobs"][:3])
    change(app, first, status_id="applied")
    change(app, third, status_id="applying")
    after = listed(app)
    ids = [job["id"] for job in after["jobs"]]
    assert ids[:2] == [second, third]
    assert ids[-1] == first
    assert after["counts"] == {"to_apply": 6, "applying": 1, "applied": 1}


def test_equal_matches_show_the_newest_first(app: AppUnderTest) -> None:
    add_jobs(app, 1, created_at="2027-01-01T00:00:00Z", fit_score=75)
    assert companies(app)[0] == "Copy 000"


@pytest.mark.parametrize(
    ("query", "count"),
    [
        ("?search=LOGISTICS", 2),
        ("?search=operations doha", 4),
        ("?search=nothing", 0),
        ("?match=good", 3),
        ("?status=applied", 1),
        ("?status=to_apply&match=strong", 3),
        ("?batch=1", 8),
        ("?batch=2", 0),
        ("?search=%25", 0),
    ],
)
def test_filters_work_alone_and_together(app: AppUnderTest, query: str, count: int) -> None:
    first = listed(app)["jobs"][0]["id"]
    change(app, first, status_id="applied")
    found = listed(app, query)
    assert (len(found["jobs"]), found["matching"]) == (count, count)
    assert sum(found["counts"].values()) == 8  # The counts do not change with the filters.


def test_search_ignores_capitals_and_accents(app: AppUnderTest) -> None:
    add_jobs(app, 1, company="Société Générale", title="\u0645\u0634\u0631\u0641")
    assert companies(app, "?search=SOCIETE") == ["Société Générale"]
    assert companies(app, "?search=\u0645\u0634\u0631\u0641") == ["Société Générale"]


@pytest.mark.parametrize("sort", ["company", "-company", "match", "-match", "status", "-status"])
def test_the_list_can_be_sorted(app: AppUnderTest, sort: str) -> None:
    change(app, 2, status_id="offer")
    change(app, 3, status_id="applying")
    rows = listed(app, f"?sort={sort}")["jobs"]
    key = {
        "company": lambda job: job["company"].casefold(),
        "match": lambda job: ["strong", "good", "stretch"].index(job["fit_label"]),
        "status": lambda job: ["to_apply", "applying", "offer"].index(job["status_id"]),
    }[sort.removeprefix("-")]
    values = [key(job) for job in rows]
    assert values == sorted(values, reverse=sort.startswith("-"))
    assert len(rows) == 8


def test_an_unknown_order_is_refused(app: AppUnderTest) -> None:
    assert app.client.get("/api/jobs?sort=fit_score").status_code == 422
    assert app.client.get("/api/jobs?match=perfect").status_code == 422


def test_a_long_list_comes_in_pages_of_50(app: AppUnderTest) -> None:
    add_jobs(app, 191)
    short = listed(app)
    assert (len(short["jobs"]), short["next_offset"]) == (199, None)
    add_jobs(app, 20, start=191)
    seen: list[int] = []
    sizes = []
    offset: int | None = 0
    while offset is not None:
        page = listed(app, f"?offset={offset}")
        assert page["matching"] == 219
        sizes.append(len(page["jobs"]))
        seen += [job["id"] for job in page["jobs"]]
        offset = page["next_offset"]
    assert sizes == [50, 50, 50, 50, 19]
    assert len(set(seen)) == 219


# --- Changing a job ---


def test_applied_fills_in_today_and_keeps_it(app: AppUnderTest, clock: Clock) -> None:
    today = clock.now.astimezone().date().isoformat()
    saved = change(app, status_id="applied").json()
    assert saved["job"]["applied_on"] == today
    assert saved["counts"] == {"to_apply": 7, "applied": 1}
    clock.now += timedelta(days=3)
    assert change(app, status_id="interview").json()["job"]["applied_on"] == today
    assert change(app, status_id="applied").json()["job"]["applied_on"] == today
    assert change(app, applied_on="2026-12-01").json()["job"]["applied_on"] == "2026-12-01"
    assert change(app, applied_on=None).json()["job"]["applied_on"] is None


def test_undo_puts_everything_back(app: AppUnderTest) -> None:
    before = details(app)
    change(app, status_id="applied")
    undone = change(app, status_id=before["status_id"], applied_on=before["applied_on"]).json()
    assert undone["job"]["status_id"] == "to_apply"
    assert undone["job"]["applied_on"] is None
    assert undone["counts"] == {"to_apply": 8}


def test_an_old_version_is_refused_with_the_newest(app: AppUnderTest) -> None:
    old = details(app)["updated_at"]
    newest = change(app, note="From Excel").json()["job"]
    answer = app.client.patch("/api/jobs/1", json={"updated_at": old, "status_id": "applied"})
    assert answer.status_code == 409
    error = answer.json()["error"]
    assert (error["code"], error["latest"]) == ("changed", newest)
    assert details(app)["status_id"] == "to_apply"


def test_every_change_makes_a_new_version(app: AppUnderTest) -> None:
    """The clock stands still in this test, as it can for two quick changes."""
    seen = {details(app)["updated_at"]}
    for note in ("a", "b", "c"):
        seen.add(change(app, note=note).json()["job"]["updated_at"])
    assert len(seen) == 4
    # The same value again is not a change.
    assert change(app, note="c").json()["job"]["updated_at"] in seen


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"status_id": "sleeping"}, 404),
        ({"applied_on": "yesterday"}, 422),
        ({"company": "Mine"}, 422),
        ({"note": "x" * 10_001}, 422),
    ],
)
def test_wrong_changes_are_refused(app: AppUnderTest, fields: dict[str, Any], status: int) -> None:
    before = details(app)
    assert change(app, **fields).status_code == status
    assert details(app) == before


def test_a_missing_job_is_named(app: AppUnderTest) -> None:
    assert app.client.get("/api/jobs/99").status_code == 404
    answer = app.client.patch("/api/jobs/99", json={"updated_at": "x"})
    assert answer.json()["error"]["code"] == "not_found"


# --- History ---


def test_the_history_tells_what_happened(app: AppUnderTest, clock: Clock) -> None:
    change(app, status_id="applied")
    change(app, follow_up_on="2027-01-05")
    change(app, note="Call")
    clock.now += timedelta(minutes=2)
    change(app, note="Call Ms Doe")  # Still the same moment of writing.
    clock.now += timedelta(hours=1)
    change(app, note="")
    events = [(e["kind"], e["old_value"], e["new_value"]) for e in details(app)["events"]]
    assert events == [
        ("note", "Call Ms Doe", ""),
        ("note", "", "Call Ms Doe"),
        ("follow_up", None, "2027-01-05"),
        ("status", "to_apply", "applied"),
        ("created", None, "to_apply"),
    ]


# --- Opening ---


def test_opening_the_posting_starts_the_application(app: AppUnderTest) -> None:
    saved = app.client.post("/api/jobs/1/open", json={"what": "posting"}).json()
    assert app.opened == [details(app)["posting_url"]]
    assert app.opened[0].startswith("https://")
    assert saved["job"]["status_id"] == "applying"
    assert [event["kind"] for event in saved["job"]["events"]][:2] == ["status", "opened_posting"]
    # Later statuses stay as they are.
    change(app, status_id="interview")
    again = app.client.post("/api/jobs/1/open", json={"what": "posting"}).json()
    assert again["job"]["status_id"] == "interview"


def test_a_browser_that_does_not_open_changes_nothing(app: AppUnderTest) -> None:
    app.state.open_link = lambda _: False
    answer = app.client.post("/api/jobs/1/open", json={"what": "posting"})
    assert answer.json()["error"]["code"] == "not_opened"
    assert details(app)["status_id"] == "to_apply"


def test_only_known_things_can_be_opened(app: AppUnderTest) -> None:
    for what in ("resume", "notes", "folder"):
        answer = app.client.post("/api/jobs/1/open", json={"what": what})
        assert answer.json()["error"]["code"] == "files_not_ready"
    for body in ({"what": "C:\\Windows"}, {"what": "posting", "url": "file:///x"}, {}):
        answer = app.client.post("/api/jobs/1/open", json=body)
        assert answer.status_code == (200 if body.get("what") == "posting" else 422)
    assert all(url.startswith("https://") for url in app.opened)


# --- Statuses ---


def statuses(app: AppUnderTest) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = app.client.get("/api/statuses").json()["statuses"]
    return found


def test_the_first_statuses_are_built_in(app: AppUnderTest) -> None:
    assert [(s["id"], s["label"], s["color"]) for s in statuses(app)] == [
        ("to_apply", "To apply", "blue"),
        ("applying", "Applying", "amber"),
        ("applied", "Applied", "teal"),
        ("interview", "Interview", "purple"),
        ("offer", "Offer", "green"),
        ("rejected", "Rejected", "red"),
        ("not_interested", "Not interested", "grey"),
        ("closed", "Closed", "grey"),
    ]
    for body in ({"label": "Mine"}, {"color": "red"}, {"is_archived": True}, {"position": 3}):
        answer = app.client.patch("/api/statuses/applied", json=body)
        assert answer.json()["error"]["code"] == "builtin"
    assert statuses(app)[0]["job_count"] == 8


def test_dad_can_add_and_change_his_own_status(app: AppUnderTest) -> None:
    added = app.client.post("/api/statuses", json={"label": " Phone call ", "color": "purple"})
    mine = added.json()["statuses"][-1]
    assert (mine["label"], mine["color"], mine["is_builtin"]) == ("Phone call", "purple", False)
    address = f"/api/statuses/{mine['id']}"
    app.client.patch(address, json={"label": "First call", "color": "green"})
    moved = app.client.patch(address, json={"position": 3}).json()["statuses"]
    assert [s["label"] for s in moved][2:5] == ["Applied", "First call", "Interview"]
    last = app.client.patch(address, json={"position": 999}).json()["statuses"]
    assert last[-1]["label"] == "First call"
    assert app.client.patch("/api/statuses/none", json={"color": "red"}).status_code == 404


def test_an_archived_status_stays_on_its_jobs(app: AppUnderTest) -> None:
    mine = app.client.post("/api/statuses", json={"label": "Test day"}).json()["statuses"][-1]
    change(app, status_id=mine["id"])
    address = f"/api/statuses/{mine['id']}"
    app.client.patch(address, json={"is_archived": True})
    assert details(app)["status_id"] == mine["id"]
    assert statuses(app)[-1]["job_count"] == 1
    assert change(app, note="Still works").status_code == 200
    assert change(app, job_id=2, status_id=mine["id"]).status_code == 404
    app.client.patch(address, json={"is_archived": False})
    assert change(app, job_id=2, status_id=mine["id"]).status_code == 200
    # A status in use can't disappear.
    with pytest.raises(sqlite3.IntegrityError), app.state.db.writing() as connection:
        connection.execute("DELETE FROM statuses WHERE id = ?", (mine["id"],))


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"label": "APPLIED"}, "duplicate"),
        ({"label": " "}, "invalid_input"),
        ({"label": "x" * 31}, "invalid_input"),
        ({"label": "Fine", "color": "#ff0000"}, "invalid_input"),
    ],
)
def test_wrong_statuses_are_refused(app: AppUnderTest, body: dict[str, Any], code: str) -> None:
    assert app.client.post("/api/statuses", json=body).json()["error"]["code"] == code
    assert len(statuses(app)) == 8

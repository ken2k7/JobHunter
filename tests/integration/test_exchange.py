from __future__ import annotations

import io
import json
import multiprocessing
import stat
import time
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from jobhelper.shared import exchange as ex
from jobhelper.shared.models import (
    ContactDetails,
    Heartbeat,
    ProfilePayload,
    RequestEnvelope,
    StatusFile,
)
from jobhelper.shared.privacy import PrivacyError

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
SAM = ContactDetails(full_name="Sam Rivera", email="sam.rivera@example.com")


def new_request(text: str = "Operations supervisor", minutes: int = 0) -> RequestEnvelope:
    payload = ProfilePayload(resume_text=text)
    created = NOW + timedelta(minutes=minutes)
    return ex.build_request(str(uuid.uuid4()), "profile", payload, SAM, created)


@pytest.fixture
def sides(tmp_path: Path) -> tuple[ex.AppExchange, ex.WorkerExchange]:
    worker = ex.WorkerExchange(tmp_path, clock=lambda: NOW)
    worker.set_up()
    return ex.AppExchange(tmp_path, clock=lambda: NOW), worker


def make_zip(request_id: str, **changes: Any) -> bytes:
    options: dict[str, Any] = {
        "kind": "batch",
        "state": "ready",
        "engine": "mock",
        "files": {"batch.json": b"{}", "postings/job_01.txt": b"text"},
        **changes,
    }
    return ex.build_result_zip(request_id=request_id, **options)


def rebuild(data: bytes, change: Any) -> bytes:
    """Rewrite a ZIP after ``change`` has edited its list of (ZipInfo, bytes)."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [(info, archive.read(info)) for info in archive.infolist()]
    members = change(members) or members
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, content in members:
            archive.writestr(info, content)
    return buffer.getvalue()


def test_requests_arrive_oldest_first(sides: Any) -> None:
    app, worker = sides
    later, earlier = new_request(minutes=5), new_request(minutes=1)
    app.send(later)
    app.send(earlier)
    assert worker.requests() == [earlier, later]


def test_contact_details_can_never_be_sent(sides: Any) -> None:
    with pytest.raises(PrivacyError):
        new_request("Sam Rivera, operations supervisor")


def test_partly_synced_requests_are_ignored_until_complete(sides: Any) -> None:
    app, worker = sides
    request = new_request("A long resume " * 50)
    app.send(request)
    path = worker.root / "requests" / f"{request.request_id}.json"
    complete = path.read_bytes()
    for cut in (0, 10, len(complete) // 2, len(complete) - 1):
        path.write_bytes(complete[:cut])
        assert worker.requests() == []
    changed = json.loads(complete)
    changed["payload"]["resume_text"] = "Something else"
    path.write_text(json.dumps(changed))
    assert worker.requests() == []
    path.write_bytes(complete)
    assert worker.requests() == [request]


def test_temporary_and_conflicted_copies_are_ignored(sides: Any) -> None:
    app, worker = sides
    request = new_request()
    app.send(request)
    folder = worker.root / "requests"
    data = (folder / f"{request.request_id}.json").read_bytes()
    for name in (
        f"{request.request_id} (conflicted copy).json",
        f"{request.request_id}-HELPER-PC.json",
        f".{uuid.uuid4().hex}.tmp",
        f"{request.request_id}.json.tmp",
        "desktop.ini",
    ):
        (folder / name).write_bytes(data)
    assert worker.requests() == [request]


def test_a_request_saved_under_another_name_is_refused(sides: Any) -> None:
    app, worker = sides
    request = new_request()
    app.send(request)
    source = worker.root / "requests" / f"{request.request_id}.json"
    source.rename(source.with_name(f"{uuid.uuid4()}.json"))
    assert worker.requests() == []


def test_oversized_requests_are_refused(sides: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    app, worker = sides
    request = new_request("x" * 5000)
    app.send(request)
    monkeypatch.setattr(ex, "MAX_REQUEST_BYTES", 1000)
    assert worker.requests() == []
    with pytest.raises(ex.ExchangeError, match="larger"):
        app.send(request)


def test_different_protocol_version_stops_both_sides(sides: Any) -> None:
    app, worker = sides
    (worker.root / "protocol.json").write_text('{"protocol_version": 2}')
    for side in (app, worker):
        with pytest.raises(ex.ExchangeError, match="needs an update"):
            side.check_protocol()


def test_missing_folder_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ex.ExchangeError) as caught:
        ex.AppExchange(tmp_path / "gone").check_protocol()
    assert caught.value.code == "folder_missing"


def test_heartbeat_age_decides_if_the_worker_is_online(sides: Any) -> None:
    app, worker = sides
    assert not app.worker_online()
    for minutes, online in ((9, True), (10, False), (60, False)):
        beat = Heartbeat(
            worker_version="1.0.0",
            at=NOW - timedelta(minutes=minutes),
            state="idle",
            engine="mock",
            engine_ready=True,
        )
        worker.write_heartbeat(beat)
        assert app.worker_online() is online


def test_cancel_status_and_acknowledgement(sides: Any) -> None:
    app, worker = sides
    request_id = new_request().request_id
    assert not worker.is_cancelled(request_id)
    app.cancel(request_id)
    app.cancel(request_id)
    assert worker.is_cancelled(request_id)

    status = StatusFile(request_id=request_id, state="cancelled", updated_at=NOW)
    worker.write_status(status)
    assert app.status(request_id) == status

    app.acknowledge(request_id, "repackage")
    app.acknowledge(request_id, "imported")
    ack = worker.acknowledgement(request_id)
    assert ack is not None
    assert ack.result == "imported"


def test_good_results_can_be_read_again_and_again(sides: Any) -> None:
    app, worker = sides
    request_id = new_request().request_id
    assert app.result(request_id) is None
    worker.write_result(request_id, make_zip(request_id))
    for _ in range(2):
        package = app.result(request_id)
        assert package.files == {"batch.json": b"{}", "postings/job_01.txt": b"text"}
        assert package.manifest.state == "ready"


def test_partly_synced_result_is_not_accepted(sides: Any) -> None:
    app, worker = sides
    request_id = new_request().request_id
    data = make_zip(request_id)
    path = worker.root / "results" / f"{request_id}.zip"
    path.parent.mkdir()
    for cut in (0, 20, len(data) // 2, len(data) - 1):
        path.write_bytes(data[:cut])
        with pytest.raises(ex.InvalidResultError):
            app.result(request_id)


def set_content(name: str, content: bytes) -> Any:
    return lambda members: [(i, content if i.filename == name else c) for i, c in members]


def add_member(name: str, content: bytes = b"x", mode: int | None = None) -> Any:
    def change(members: list[Any]) -> list[Any]:
        info = zipfile.ZipInfo(name)
        if mode is not None:
            info.create_system = 3
            info.external_attr = mode << 16
        return [*members, (info, content)]

    return change


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (set_content("batch.json", b"[]"), "bad_hash"),
        (set_content("batch.json", b"longer"), "bad_hash"),
        (set_content("manifest.json", b"{}"), "bad_manifest"),
        (lambda m: [x for x in m if x[0].filename != "batch.json"], "file_list_differs"),
        (lambda m: [x for x in m if x[0].filename != "manifest.json"], "no_manifest"),
        (add_member("extra.json"), "file_list_differs"),
        (add_member("../outside.json"), "bad_file_name"),
        (add_member("/absolute.json"), "bad_file_name"),
        (add_member("C:/windows.json"), "bad_file_name"),
        (add_member("..\\outside.json"), "bad_file_name"),
        (add_member("run.exe"), "bad_file_name"),
        (add_member("folder/"), "bad_file_name"),
        (add_member("link.txt", b"/etc/passwd", stat.S_IFLNK | 0o777), "bad_file_type"),
    ],
)
def test_changed_results_are_refused(change: Any, code: str) -> None:
    request_id = str(uuid.uuid4())
    with pytest.raises(ex.InvalidResultError) as caught:
        ex.open_result_zip(rebuild(make_zip(request_id), change), request_id)
    assert caught.value.code == code


def test_repeated_member_names_are_refused() -> None:
    request_id = str(uuid.uuid4())
    with pytest.warns(UserWarning, match="Duplicate name"):
        data = rebuild(make_zip(request_id), add_member("batch.json", b"{}"))
    with pytest.raises(ex.InvalidResultError) as caught:
        ex.open_result_zip(data, request_id)
    assert caught.value.code == "repeated_file"


def test_a_result_for_another_request_is_refused() -> None:
    with pytest.raises(ex.InvalidResultError) as caught:
        ex.open_result_zip(make_zip(str(uuid.uuid4())), str(uuid.uuid4()))
    assert caught.value.code == "wrong_request"


def test_size_and_count_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    request_id = str(uuid.uuid4())
    bomb = make_zip(request_id, files={"batch.json": b"0" * 1_000_000})
    assert len(bomb) < 10_000
    monkeypatch.setattr(ex, "MAX_UNPACKED_BYTES", 500_000)
    with pytest.raises(ex.InvalidResultError) as caught:
        ex.open_result_zip(bomb, request_id)
    assert caught.value.code == "too_large"
    with pytest.raises(ex.InvalidResultError):
        make_zip(request_id, files={"batch.json": b"0" * 1_000_000})

    many = make_zip(request_id, files={f"jobs/job_{n:03d}.json": b"{}" for n in range(150)})
    monkeypatch.setattr(ex, "MAX_ZIP_FILES", 100)
    with pytest.raises(ex.InvalidResultError) as caught:
        ex.open_result_zip(many, request_id)
    assert caught.value.code == "too_many_files"


@given(st.binary(max_size=400))
def test_random_bytes_never_open_as_a_result(data: bytes) -> None:
    with pytest.raises(ex.InvalidResultError):
        ex.open_result_zip(data, str(uuid.uuid4()))


json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(),
    lambda children: st.lists(children) | st.dictionaries(st.text(), children),
    max_leaves=15,
)


@given(st.dictionaries(st.text(), json_values, max_size=5))
def test_hash_does_not_depend_on_order_or_formatting(payload: dict[str, Any]) -> None:
    try:
        sent = json.dumps(payload, indent=4, ensure_ascii=True)
        expected = ex.payload_hash(payload)
    except UnicodeEncodeError:
        return
    received = json.loads(sent)
    assert ex.payload_hash(received) == expected
    assert ex.payload_hash(dict(reversed(list(payload.items())))) == expected


@pytest.mark.parametrize("value", [float("inf"), float("nan")])
def test_numbers_that_json_cannot_hold_are_refused(value: float) -> None:
    with pytest.raises(ValueError, match="not JSON compliant"):
        ex.canonical_json({"amount": value})


def test_each_side_deletes_only_its_own_files_after_fourteen_days(sides: Any) -> None:
    app, worker = sides
    request = new_request()
    app.send(request)
    worker.write_status(StatusFile(request_id=request.request_id, state="ready", updated_at=NOW))
    worker.write_result(request.request_id, make_zip(request.request_id))
    app.acknowledge(request.request_id)

    def files() -> set[str]:
        return {p.parent.name for p in app.root.rglob(f"{request.request_id}.*")}

    app.clock = worker.clock = lambda: NOW + timedelta(days=13, hours=23)
    app.clean_up()
    worker.clean_up()
    assert files() == {"requests", "status", "results", "acks"}

    app.clock = worker.clock = lambda: NOW + timedelta(days=14)
    app.clean_up()
    assert files() == {"status", "results", "acks"}
    worker.clean_up()
    assert files() == {"acks"}
    app.clean_up()
    assert files() == set()


def _worker_process(root: str, ids: list[str], stop_after: int) -> None:
    """Answers requests in its own process and can stop half-way, like a closed laptop."""
    worker = ex.WorkerExchange(Path(root))
    worker.set_up()
    done = 0
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        for request in worker.requests():
            if (worker.root / "results" / f"{request.request_id}.zip").exists():
                continue
            worker.write_result(request.request_id, make_zip(request.request_id))
            done += 1
            if done == stop_after:
                return
        if all((worker.root / "results" / f"{i}.zip").exists() for i in ids):
            return
        time.sleep(0.02)


def test_two_processes_exchange_stop_and_continue(tmp_path: Path) -> None:
    app = ex.AppExchange(tmp_path)
    requests = [new_request(minutes=n) for n in range(4)]
    ids = [r.request_id for r in requests]
    context = multiprocessing.get_context("spawn")

    first = context.Process(target=_worker_process, args=(str(tmp_path), ids, 2))
    first.start()
    for request in requests:
        app.send(request)
    first.join(timeout=30)
    assert first.exitcode == 0
    finished = [i for i in ids if app.result(i) is not None]
    assert len(finished) == 2
    before = {i: (tmp_path / "results" / f"{i}.zip").read_bytes() for i in finished}

    second = context.Process(target=_worker_process, args=(str(tmp_path), ids, 99))
    second.start()
    for request in requests:
        app.send(request)  # Sending again must change nothing.
    second.join(timeout=30)
    assert second.exitcode == 0
    assert all(app.result(i) is not None for i in ids)
    assert all((tmp_path / "results" / f"{i}.zip").read_bytes() == before[i] for i in finished)

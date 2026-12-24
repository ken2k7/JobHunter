from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from jobhelper.shared import answers, models
from jobhelper.shared.schemas import SchemaNotStrictError, strict_schema

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sample_person"
HASH = hashlib.sha256(b"x").hexdigest()
NOW = "2026-12-24T12:00:00Z"
REQUEST_ID = "7c1b5b3e-6a53-4b4e-9a5c-0f1b0a3f2d11"


def load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def final_job() -> dict[str, Any]:
    """The example in SPEC.md Sections 9.7 to 9.9."""
    return {
        "job_key": "job_01",
        "fingerprint": HASH,
        "company": "Example Logistics",
        "title": "Operations Supervisor",
        "location": "Doha, Qatar",
        "posting_url": "https://example.com/view/1",
        "apply_url": "https://example.com/apply/1",
        "canonical_url": "https://example.com/apply/1",
        "source": "company_site",
        "posted_on": "2026-12-20",
        "closes_on": None,
        "salary_text": None,
        "verification": {"state": "confirmed_open", "checked_at": NOW, "evidence": "Apply button"},
        "fit": {
            "score": 82,
            "label": "strong",
            "reasons": ["Has led shift teams of a similar size"],
            "gaps": ["Posting asks for SAP; not in profile"],
            "check_first": [],
        },
        "notes": {"company": "Runs warehouses.", "position": "Leads a shift.", "sources": []},
        "resume": {
            "headline": {"text": "Operations supervisor", "source_ids": ["S1", "E1"]},
            "summary": [{"text": "12 years in operations.", "source_ids": ["S1"]}],
            "experience": [
                {
                    "experience_id": "E1",
                    "bullets": [{"text": "Led 18 staff.", "source_ids": ["E1B1"]}],
                }
            ],
            "skill_ids": ["K1"],
            "education_ids": ["D1"],
            "certification_ids": ["C1"],
            "language_ids": ["L1"],
        },
        "change_reasons": [
            {
                "section": "experience",
                "target_id": "E1",
                "reason": "The posting puts team leadership first.",
                "requirement": "Experience supervising shift teams",
            }
        ],
        "posting_file": "postings/job_01.txt",
    }


VALID: list[tuple[type[BaseModel], Any]] = [
    (models.ContactDetails, load("contact")),
    (models.Profile, load("profile")),
    (models.Profile, load("profile_sparse")),
    (models.Preferences, load("preferences")),
    *[(models.Employer, e) for e in load("employers")],
    (models.FinalJob, final_job()),
    (
        models.Heartbeat,
        {
            "worker_version": "1.0.0",
            "at": NOW,
            "state": "idle",
            "engine": "codex",
            "engine_ready": True,
            "current_request_id": None,
        },
    ),
    (
        models.StatusFile,
        {
            "request_id": REQUEST_ID,
            "state": "running",
            "stage": "verify_postings",
            "stage_number": 6,
            "stage_count": 11,
            "message": "Checking that jobs are still open",
            "counts": {"found": 143, "unique": 88, "open": 41, "selected": 0},
            "warnings": [],
            "updated_at": NOW,
        },
    ),
]


@pytest.mark.parametrize(("model", "data"), VALID, ids=lambda v: getattr(v, "__name__", ""))
def test_valid_data_passes_and_survives_a_round_trip(model: type[BaseModel], data: Any) -> None:
    parsed = model.model_validate(data)
    assert model.model_validate_json(parsed.model_dump_json()) == parsed


@pytest.mark.parametrize(("model", "data"), VALID, ids=lambda v: getattr(v, "__name__", ""))
def test_extra_fields_fail(model: type[BaseModel], data: Any) -> None:
    with pytest.raises(ValidationError, match="extra"):
        model.model_validate({**data, "surprise": 1})


@pytest.mark.parametrize(
    "path",
    [
        ["headline"],
        ["experience", 0, "employer"],
        ["experience", 0, "end"],
        ["skills", 0, "aliases"],
        ["education", 0, "start"],
    ],
)
def test_missing_profile_fields_fail(path: list[Any]) -> None:
    data = load("profile")
    parent = data
    for step in path[:-1]:
        parent = parent[step]
    del parent[path[-1]]
    with pytest.raises(ValidationError, match="Field required"):
        models.Profile.model_validate(data)


def test_repeated_profile_ids_fail() -> None:
    data = load("profile")
    data["skills"][0]["id"] = "E1B1"
    with pytest.raises(ValidationError, match="more than once: E1B1"):
        models.Profile.model_validate(data)


@pytest.mark.parametrize("value", ["2019-13", "March 2019", "19", "2019-3"])
def test_unclear_dates_fail_instead_of_being_guessed(value: str) -> None:
    data = load("profile")
    data["experience"][0]["start"] = value
    with pytest.raises(ValidationError):
        models.Profile.model_validate(data)


@pytest.mark.parametrize("size", [0, 7, 20])
def test_batch_size_must_be_one_of_the_choices(size: int) -> None:
    with pytest.raises(ValidationError):
        models.Preferences.model_validate({**load("preferences"), "batch_size": size})


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "file:///etc/passwd", "ftp://example.com", "https://a b.com"]
)
def test_only_web_links_are_accepted(url: str) -> None:
    with pytest.raises(ValidationError):
        models.SourceLink.model_validate({"title": "x", "url": url})


def request(**changes: Any) -> dict[str, Any]:
    return {
        "protocol_version": 1,
        "request_id": REQUEST_ID,
        "type": "batch",
        "created_at": NOW,
        "app_version": "1.0.0",
        "payload_sha256": HASH,
        "payload": {
            "profile": load("profile"),
            "preferences": load("preferences"),
            "employers": load("employers"),
            "known_jobs": [{"fingerprint": HASH, "canonical_url": "https://example.com/jobs/1"}],
        },
        **changes,
    }


def test_request_payload_must_match_its_type() -> None:
    parsed = models.RequestEnvelope.model_validate(request())
    assert isinstance(parsed.parsed_payload(), models.BatchPayload)
    with pytest.raises(ValidationError):
        models.RequestEnvelope.model_validate(request(type="profile"))


def test_contact_details_do_not_fit_in_a_request() -> None:
    data = request()
    data["payload"]["contact"] = load("contact")
    with pytest.raises(ValidationError):
        models.RequestEnvelope.model_validate(data)


@pytest.mark.parametrize(
    "request_id",
    [REQUEST_ID.upper(), "not-an-id", "7c1b5b3e-6a53-1b4e-9a5c-0f1b0a3f2d11", "../etc/passwd"],
)
def test_request_ids_must_be_lowercase_uuid4(request_id: str) -> None:
    with pytest.raises(ValidationError):
        models.RequestEnvelope.model_validate(request(request_id=request_id))


def test_times_are_stored_as_utc() -> None:
    doha = timezone(timedelta(hours=3))
    beat = models.Acknowledgement(
        request_id=REQUEST_ID, result="imported", at=datetime(2026, 12, 24, 15, 0, tzinfo=doha)
    )
    assert beat.at == datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    assert '"2026-12-24T12:00:00Z"' in beat.model_dump_json()
    with pytest.raises(ValidationError):
        models.Acknowledgement.model_validate(
            {"request_id": REQUEST_ID, "result": "imported", "at": "2026-12-24T12:00:00"}
        )


@pytest.mark.parametrize(
    ("score", "label"),
    [(100, "strong"), (75, "strong"), (74, "good"), (60, "good"), (59, "stretch"), (45, "stretch")],
)
def test_labels_follow_the_score(score: int, label: str) -> None:
    assert models.fit_label(score) == label


def test_weak_mislabelled_and_closed_jobs_are_refused() -> None:
    assert models.fit_label(44) is None
    for path, value in ((("fit", "score"), 44), (("fit", "label"), "good")):
        data = copy.deepcopy(final_job())
        data[path[0]][path[1]] = value
        with pytest.raises(ValidationError):
            models.FinalJob.model_validate(data)
    data = final_job()
    data["verification"]["state"] = "closed"
    with pytest.raises(ValidationError, match="closed job"):
        models.FinalJob.model_validate(data)


ANSWERS = [
    answers.ProfileAnswer,
    answers.SearchPlanAnswer,
    answers.EmployerListAnswer,
    answers.WebResearchAnswer,
    answers.ScoreAnswer,
    answers.CompanyBriefAnswer,
    answers.TailorAnswer,
    answers.VerifyAnswer,
    answers.FixLinesAnswer,
]


def objects_in(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [found for child in node for found in objects_in(child)]
    if not isinstance(node, dict):
        return []
    found = [node] if node.get("type") == "object" else []
    return found + [f for child in node.values() for f in objects_in(child)]


@pytest.mark.parametrize("model", ANSWERS)
def test_answer_schemas_are_strict(model: type[BaseModel]) -> None:
    schema = strict_schema(model)
    found = objects_in(schema)
    assert found
    for node in found:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])
    text = json.dumps(schema)
    for keyword in ('"default"', '"pattern"', '"minLength"', '"title": "', '"format"'):
        assert keyword not in text


def test_optional_values_become_nullable_and_required() -> None:
    schema = strict_schema(answers.SearchPlanAnswer)["$defs"]["PlannedSearch"]
    assert "city" in schema["required"]
    assert {"type": "null"} in schema["properties"]["city"]["anyOf"]


def test_free_form_objects_cannot_be_made_strict() -> None:
    with pytest.raises(SchemaNotStrictError, match="adapter_config"):
        strict_schema(models.Employer)

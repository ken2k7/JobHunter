"""Reading text, places and job pages."""

from __future__ import annotations

from datetime import date

import pytest

from jobhelper.shared.models import PreferredLocation
from jobhelper.worker.pipeline.locations import match_location
from jobhelper.worker.pipeline.text import contains_words, country_name, fold, html_to_text
from jobhelper.worker.sources.generic_page import parse_date, read_posting

DOHA = [PreferredLocation(country="Qatar", cities=["Doha"])]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Doha, Qatar", "match"),
        ("DOHA", "match"),
        ("Doha, QA", "match"),
        ("Qatar", "match"),
        ("Al Wakrah, Qatar", "other_city"),
        ("Berlin, Germany", "mismatch"),
        ("Berlin", "unknown"),
        ("Berlin, Germany / Doha, Qatar", "match"),
        ("Remote", "unknown"),
        ("Tbilisi, Georgia", "unknown"),
        ("Wilmington, DE", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_places_are_compared_and_unknown_is_not_a_mismatch(text: str | None, expected: str) -> None:
    assert match_location(text, DOHA) == expected


def test_relocation_accepts_any_city_in_the_country() -> None:
    assert match_location("Al Wakrah, Qatar", DOHA, relocation=True) == "match"
    assert match_location("Dubai, UAE", DOHA, relocation=True) == "mismatch"


def test_country_codes_become_names() -> None:
    assert [country_name(c) for c in ("qa", "DE", "Qatar", "ZZ", None)] == [
        "Qatar",
        "Germany",
        "Qatar",
        "ZZ",
        None,
    ]


def test_words_are_compared_as_whole_words() -> None:
    assert fold("  Café-Résumé ") == "cafe resume"
    assert contains_words("Knows SAP well", "sap")
    assert not contains_words("Reply ASAP", "SAP")
    assert not contains_words("anything", "")


def test_html_becomes_plain_text() -> None:
    text = html_to_text("<p>One</p><script>bad()</script><ul><li>Two</li><li>Three</li></ul>")
    assert text == "One\n- Two\n- Three"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-20", date(2026, 12, 20)),
        ("2026-12-20T10:00:00+03:00", date(2026, 12, 20)),
        ("20 December 2026", date(2026, 12, 20)),
        ("Dec 20, 2026", date(2026, 12, 20)),
        ("03/04/2026", None),
        ("2026-13-45", None),
        ("soon", None),
        (None, None),
        (5, None),
    ],
)
def test_only_clear_dates_are_used(text: object, expected: date | None) -> None:
    assert parse_date(text) == expected


def page(body: str) -> str:
    about = "You will lead a shift team in our warehouse and plan the daily work. " * 8
    return f"<html><body><main><h1>Supervisor</h1><p>{about}</p>{body}</main></body></html>"


def test_apply_routes_are_found() -> None:
    url = "https://example.com/jobs/1"
    assert read_posting(page('<a href="/apply/1">Apply now</a>'), url).apply_url == (
        "https://example.com/apply/1"
    )
    assert read_posting(page("<button>Apply</button>"), url).has_apply_route
    assert read_posting(page("<p>Send your CV to jobs@example.com</p>"), url).has_apply_route
    for closed in ("<button disabled>Apply</button>", "<p>We apply high standards.</p>", ""):
        assert not read_posting(page(closed), url).has_apply_route


@pytest.mark.parametrize(
    "notice",
    [
        "We are no longer accepting applications.",
        "Applications are now closed.",
        "This position has been filled.",
        "This job is no longer available.",
        "This vacancy has expired.",
    ],
)
def test_closed_notices_are_found(notice: str) -> None:
    assert read_posting(page(f"<p>{notice}</p>"), "https://example.com/1").says_closed


def test_ordinary_text_is_not_a_closed_notice() -> None:
    text = "<p>Applications close on 20 January 2027. We work closely with drivers.</p>"
    assert not read_posting(page(text), "https://example.com/1").says_closed


def test_sign_in_walls_are_found_only_on_short_pages() -> None:
    wall = "<html><body><h1>Example</h1><p>Please log in to continue</p></body></html>"
    assert read_posting(wall, "https://example.com/1").is_wall
    assert not read_posting(page("<p>Please log in to track it</p>"), "https://e.com/1").is_wall


def test_damaged_structured_data_does_not_stop_the_reader() -> None:
    broken = page('<script type="application/ld+json">{"@type": "JobPosting", </script>')
    details = read_posting(broken, "https://example.com/1")
    assert details.title == "Supervisor"
    assert not details.structured

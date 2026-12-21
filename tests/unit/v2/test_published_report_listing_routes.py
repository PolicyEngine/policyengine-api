"""The public listing of published reports, for the website's research page.

Anyone lists a country's published reports, with no credential, as cards:
slug, title, summary, author IDs, tags, the date the report data last changed
and the card image's type and SHA-256, newest report data first, a page at a
time. With a slug, the listing holds the one page that has or had it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from policyengine_api.migration_flags import infer_route_group
from policyengine_api.services.v2.published_reports.types import (
    PublishedImageSummary,
    PublishedReportCardRead,
    PublishedReportPage,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublishedReportStorageError,
)
from tests.unit.v2.user_route_support import RecordingService, user_route_client

LISTING_PATH = "/v2/published-reports"
FIRST_ID = UUID("00000000-0000-0000-0000-000000000063")
SECOND_ID = UUID("00000000-0000-0000-0000-000000000064")
DIGEST = "a" * 64


def _page() -> PublishedReportPage:
    return PublishedReportPage(
        items=(
            PublishedReportCardRead(
                id=FIRST_ID,
                slug="child-tax-credit",
                country_id="us",
                title="Expanded child tax credit",
                summary="What a larger child tax credit costs.",
                author_ids=["nikhil-woodruff"],
                tags=["us", "child-tax-credit"],
                report_data_last_modified=datetime(2026, 11, 29, 9, tzinfo=UTC),
                image=PublishedImageSummary(media_type="image/webp", sha256=DIGEST),
            ),
            PublishedReportCardRead(
                id=SECOND_ID,
                slug="flat-tax",
                country_id="us",
                title="A flat tax",
                summary="Who gains from a flat tax.",
                author_ids=["max-ghenis", "nikhil-woodruff"],
                tags=[],
                report_data_last_modified=datetime(2026, 11, 28, 9, tzinfo=UTC),
                image=None,
            ),
        ),
        offset=0,
        limit=100,
        has_more=False,
    )


def _public_client(publications: RecordingService):
    # The default authenticator fails closed: no credential is ever accepted.
    user_types = RecordingService()
    client, _flask_calls = user_route_client(
        require_user=None,
        v2_published_report_service_factory=lambda: publications,
        v2_user_type_service_factory=lambda: user_types,
    )
    return client, user_types


def test_anyone_lists_published_reports_as_cards() -> None:
    publications = RecordingService(_page())
    client, user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}?country_id=us")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "items": [
                {
                    "id": str(FIRST_ID),
                    "slug": "child-tax-credit",
                    "country_id": "us",
                    "title": "Expanded child tax credit",
                    "summary": "What a larger child tax credit costs.",
                    "author_ids": ["nikhil-woodruff"],
                    "tags": ["us", "child-tax-credit"],
                    "report_data_last_modified": "2026-11-29T09:00:00Z",
                    "image": {"media_type": "image/webp", "sha256": DIGEST},
                },
                {
                    "id": str(SECOND_ID),
                    "slug": "flat-tax",
                    "country_id": "us",
                    "title": "A flat tax",
                    "summary": "Who gains from a flat tax.",
                    "author_ids": ["max-ghenis", "nikhil-woodruff"],
                    "tags": [],
                    "report_data_last_modified": "2026-11-28T09:00:00Z",
                    "image": None,
                },
            ],
            "offset": 0,
            "limit": 100,
            "has_more": False,
        },
    }
    assert publications.calls == [
        (
            "list_published_reports",
            {"country_id": "us", "slug": None, "offset": 0, "limit": 100},
        )
    ]
    assert user_types.calls == []


def test_a_reader_asks_for_a_page_of_the_listing() -> None:
    publications = RecordingService(_page())
    client, _user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}?country_id=UK&offset=20&limit=10")

    assert response.status_code == 200
    assert publications.calls == [
        (
            "list_published_reports",
            {"country_id": "uk", "slug": None, "offset": 20, "limit": 10},
        )
    ]


@pytest.mark.parametrize("slug", ["child-tax-credit", "ctc2026", "c", "s" * 100])
def test_a_reader_asks_for_the_page_at_a_slug(slug: str) -> None:
    publications = RecordingService(_page())
    client, _user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}?country_id=us&slug={slug}")

    assert response.status_code == 200
    assert publications.calls == [
        (
            "list_published_reports",
            {"country_id": "us", "slug": slug, "offset": 0, "limit": 100},
        )
    ]


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?country_id=xx",
        "?country_id=us&country_id=uk",
        "?country_id=us&offset=-1",
        "?country_id=us&limit=0",
        "?country_id=us&limit=501",
        "?country_id=us&limit=10&limit=20",
        "?country_id=us&tag=us",
        "?country_id=us&slug=",
        "?country_id=us&slug=Child-tax-credit",
        "?country_id=us&slug=child--tax-credit",
        "?country_id=us&slug=child_tax_credit",
        "?country_id=us&slug=child%22tax",
        f"?country_id=us&slug={'s' * 101}",
        "?country_id=us&slug=flat-tax&slug=child-tax-credit",
    ],
)
def test_the_listing_checks_its_query(query: str) -> None:
    publications = RecordingService(_page())
    client, _user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}{query}")

    assert response.status_code == 422
    assert publications.calls == []


def test_unavailable_storage_answers_503() -> None:
    publications = RecordingService()
    publications.error = PublishedReportStorageError("down")
    client, _user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}?country_id=us")

    assert response.status_code == 503
    assert response.json()["message"] == "V2 report storage is unavailable"


def test_the_listing_is_logged_with_reports() -> None:
    assert infer_route_group(LISTING_PATH) == "report"


def test_openapi_documents_the_listing_without_security() -> None:
    client, _user_types = _public_client(RecordingService(_page()))

    paths = client.get("/v2/openapi.json").json()["paths"]

    listing = paths[LISTING_PATH]["get"]
    assert set(paths[LISTING_PATH]) == {"get"}
    assert "security" not in listing
    assert set(listing["responses"]) >= {"200", "422", "500", "503"}
    assert {
        parameter["name"]: parameter["required"] for parameter in listing["parameters"]
    } == {"country_id": True, "slug": False, "offset": False, "limit": False}


def test_a_country_with_no_published_reports_lists_none() -> None:
    publications = RecordingService(
        PublishedReportPage(items=(), offset=0, limit=100, has_more=False)
    )
    client, _user_types = _public_client(publications)

    response = client.get(f"{LISTING_PATH}?country_id=uk")

    assert response.status_code == 200
    assert response.json()["result"] == {
        "items": [],
        "offset": 0,
        "limit": 100,
        "has_more": False,
    }

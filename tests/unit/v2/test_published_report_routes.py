"""Routes that publish a saved report, and the public read of a published report.

The owner's routes take a user credential. Publishing, editing and moving a
page to a newer run need author or above; reading the owner's page and
withdrawing it need only ownership. Anyone reads a published report, with no
credential, by its saved report's ID. Every read gives the page's slug,
each card's width, caption and side text, its picture's credit, and whether
the picture shows only on the research page's card.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from policyengine_api.data.v2.models import UserType
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    MAXIMUM_USER_WRITE_REQUEST_BYTES,
)
from policyengine_api.migration_flags import infer_route_group
from policyengine_api.services.v2.published_reports import validators
from policyengine_api.services.v2.published_reports.types import (
    MarkdownBlock,
    OutputBlock,
    PublicationRead,
    PublicationVersionRead,
    PublishedImageSummary,
    PublishedReportRead,
    PublishedSavedReportRead,
)
from policyengine_api.services.v2.published_reports.validators import (
    PublicationCalculationNotFoundError,
    PublicationCalculationUnusableError,
    PublicationChartHouseholdMissingError,
    PublicationExistsError,
    PublicationHouseholdNotFoundError,
    PublicationNotFoundError,
    PublicationRunAlreadyShownError,
    PublicationRunNotFoundError,
    PublicationRunNotSucceededError,
    PublishedReportNotFoundError,
    PublishedReportStorageError,
    PublishedVersionNotFoundError,
    UnpublishableUserReportError,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultUnreadableError,
)
from policyengine_api.services.v2.user_reports.types import SharedBaselineReformRead
from policyengine_api.services.v2.user_reports.validators import (
    PublishedUserReportRepointError,
    UserReportNotFoundError,
)
from policyengine_api.services.v2.user_types.validators import (
    UserTypeBelowMinimumError,
)
from tests.unit.v2.published_report_support import (
    output_block,
    publication_body,
    without_run,
)
from tests.unit.v2.stored_report_support import (
    FakeReportService,
    report_read,
    report_route_client,
    report_run_read,
)
from tests.unit.v2.user_route_support import (
    PRINCIPAL,
    RecordingService,
    user_route_client,
)

USER_REPORT_ID = UUID("00000000-0000-0000-0000-000000000063")
RUN_ID = UUID("00000000-0000-0000-0000-000000000064")
SLUG = "expanding-the-child-tax-credit"
PUBLICATION_PATH = f"/v2/user-reports/{USER_REPORT_ID}/publication"
PUBLIC_PATH = f"/v2/published-reports/{USER_REPORT_ID}"
PUBLISHED_AT = datetime(2026, 11, 28, 9, tzinfo=UTC)
HALF_WIDTH_CARD = output_block(
    "poverty_impact",
    width="half",
    caption="Source: PolicyEngine, 2026.",
    side_text="Child poverty falls most.",
)
CONTENT = [
    {"type": "markdown", "markdown": "## Why this reform"},
    output_block("budgetary_impact"),
    HALF_WIDTH_CARD,
]
EXPECTED_VERSION = {
    "run_id": str(RUN_ID),
    "country_package_version": "1.5.0",
    "policyengine_version": "4.2.0",
    "published_at": "2026-11-28T09:00:00Z",
}


def _content_blocks() -> list[MarkdownBlock | OutputBlock]:
    return [
        MarkdownBlock(type="markdown", markdown="## Why this reform"),
        OutputBlock(type="output", output="budgetary_impact"),
        OutputBlock.model_validate(HALF_WIDTH_CARD),
    ]


def _version() -> PublicationVersionRead:
    return PublicationVersionRead(
        run_id=RUN_ID,
        country_package_version="1.5.0",
        policyengine_version="4.2.0",
        published_at=PUBLISHED_AT,
    )


def _publication() -> PublicationRead:
    return PublicationRead(
        user_report_id=USER_REPORT_ID,
        slug=SLUG,
        country_id="us",
        summary="What a larger child tax credit costs.",
        author_ids=["nikhil-woodruff"],
        tags=["us"],
        content=_content_blocks(),
        show_past_versions=False,
        versions=(_version(),),
        published_at=PUBLISHED_AT,
        updated_at=PUBLISHED_AT + timedelta(hours=1),
        image=None,
        image_credit=None,
        hide_header_image=False,
    )


IMAGE = PublishedImageSummary(media_type="image/png", sha256="a" * 64)
EXPECTED_IMAGE = {"media_type": "image/png", "sha256": "a" * 64}
EXPECTED_PUBLICATION = {
    "user_report_id": str(USER_REPORT_ID),
    "slug": SLUG,
    "country_id": "us",
    "summary": "What a larger child tax credit costs.",
    "author_ids": ["nikhil-woodruff"],
    "tags": ["us"],
    "content": CONTENT,
    "show_past_versions": False,
    "versions": [EXPECTED_VERSION],
    "published_at": "2026-11-28T09:00:00Z",
    "updated_at": "2026-11-28T10:00:00Z",
    "image": None,
    "image_credit": None,
    "hide_header_image": False,
}


def _published_report() -> PublishedReportRead:
    return PublishedReportRead(
        id=USER_REPORT_ID,
        slug=SLUG,
        country_id="us",
        title="Expanded child tax credit",
        summary="What a larger child tax credit costs.",
        author_ids=["nikhil-woodruff"],
        tags=["us"],
        content=_content_blocks(),
        show_past_versions=False,
        saved_report=PublishedSavedReportRead(
            source_note="From the chat",
            validation=None,
            budget_window_years=None,
            baseline_reform=SharedBaselineReformRead(name="Plan A"),
            archived=True,
        ),
        version=_version(),
        versions=(_version(),),
        published_at=PUBLISHED_AT,
        updated_at=PUBLISHED_AT + timedelta(hours=1),
        report=report_read(
            label="Expanded child tax credit", run=report_run_read(id=RUN_ID)
        ),
        image=IMAGE,
        image_credit=None,
        hide_header_image=False,
    )


def _client(
    publications: RecordingService | None = None,
    user_types: RecordingService | None = None,
    **client_options: Any,
):
    publications = publications or RecordingService(_publication())
    user_types = user_types or RecordingService(UserType.AUTHOR)
    client, _flask_calls = user_route_client(
        v2_published_report_service_factory=lambda: publications,
        v2_user_type_service_factory=lambda: user_types,
        **client_options,
    )
    return client, publications, user_types


AUTHOR_CHECK = (
    "require_minimum_user_type",
    {"principal": PRINCIPAL, "minimum": UserType.AUTHOR},
)


def test_an_author_publishes_a_saved_report() -> None:
    client, publications, user_types = _client()

    response = client.post(
        f"{PUBLICATION_PATH}?country_id=us",
        json=publication_body(
            RUN_ID,
            slug=SLUG,
            content=[{"type": "output", "output": "budgetary_impact"}],
        ),
    )

    assert response.status_code == 201
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {"item": EXPECTED_PUBLICATION},
    }
    assert user_types.calls == [AUTHOR_CHECK]
    ((method, arguments),) = publications.calls
    assert method == "publish_report"
    assert arguments["principal"] == PRINCIPAL
    assert arguments["country_id"] == "us"
    assert arguments["user_report_id"] == USER_REPORT_ID
    assert arguments["publication_input"].run_id == RUN_ID
    assert arguments["publication_input"].slug == SLUG
    assert arguments["publication_input"].tags == ["us", "child-tax-credit"]
    assert [block.model_dump() for block in arguments["publication_input"].content] == [
        output_block("budgetary_impact")
    ]


def test_the_author_changes_the_slug_and_a_cards_layout() -> None:
    client, publications, _user_types = _client()

    response = client.patch(
        f"{PUBLICATION_PATH}?country_id=us",
        json={"slug": SLUG, "content": [HALF_WIDTH_CARD]},
    )

    assert response.status_code == 200
    assert response.json()["result"]["item"] == EXPECTED_PUBLICATION
    edit = publications.calls[0][1]["publication_input"]
    assert edit.model_fields_set == {"slug", "content"}
    assert edit.slug == SLUG
    assert [block.model_dump() for block in edit.content] == [HALF_WIDTH_CARD]


@pytest.mark.parametrize(
    ("method", "body"),
    [("POST", publication_body(RUN_ID, slug=SLUG)), ("PATCH", {"slug": SLUG})],
)
def test_a_slug_another_page_has_answers_a_conflict(
    method: str, body: dict[str, Any]
) -> None:
    refusal = f"Another published report has the slug {SLUG}"
    publications = RecordingService()
    publications.error = validators.PublicationSlugTakenError(refusal)
    client, _publications, _user_types = _client(publications)

    response = client.request(method, f"{PUBLICATION_PATH}?country_id=us", json=body)

    assert response.status_code == 409
    assert response.json()["message"] == refusal


def test_the_author_edits_the_page_and_moves_it_to_another_run() -> None:
    client, publications, user_types = _client()

    edited = client.patch(
        f"{PUBLICATION_PATH}?country_id=us", json={"show_past_versions": True}
    )
    moved = client.post(
        f"{PUBLICATION_PATH}/versions?country_id=us", json={"run_id": str(RUN_ID)}
    )

    assert edited.status_code == 200
    assert edited.json()["result"]["item"] == EXPECTED_PUBLICATION
    assert moved.status_code == 201
    assert moved.json()["result"]["item"] == EXPECTED_PUBLICATION
    assert user_types.calls == [AUTHOR_CHECK, AUTHOR_CHECK]
    assert [method for method, _arguments in publications.calls] == [
        "update_publication",
        "add_publication_version",
    ]
    edit = publications.calls[0][1]["publication_input"]
    assert edit.model_fields_set == {"show_past_versions"}
    assert publications.calls[1][1]["version_input"].run_id == RUN_ID


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", PUBLICATION_PATH, publication_body(RUN_ID)),
        ("PATCH", PUBLICATION_PATH, {"tags": []}),
        ("POST", f"{PUBLICATION_PATH}/versions", {"run_id": str(RUN_ID)}),
    ],
)
def test_publishing_editing_and_moving_need_author_or_above(
    method: str, path: str, body: dict[str, Any]
) -> None:
    user_types = RecordingService()
    user_types.error = UserTypeBelowMinimumError("Only authors and admins may do this")
    client, publications, _user_types = _client(user_types=user_types)

    response = client.request(method, f"{path}?country_id=us", json=body)

    assert response.status_code == 403
    assert response.json()["message"] == "Only authors and admins may do this"
    assert publications.calls == []


def test_the_owner_reads_and_withdraws_the_page_whatever_their_type() -> None:
    client, publications, user_types = _client()

    read = client.get(f"{PUBLICATION_PATH}?country_id=us")
    publications.next_result = None
    withdrawn = client.delete(f"{PUBLICATION_PATH}?country_id=us")

    assert read.status_code == 200
    assert read.json()["result"]["item"] == EXPECTED_PUBLICATION
    assert withdrawn.status_code == 204
    assert withdrawn.content == b""
    assert user_types.calls == []
    assert publications.calls == [
        (
            "get_publication",
            {
                "principal": PRINCIPAL,
                "country_id": "us",
                "user_report_id": USER_REPORT_ID,
            },
        ),
        (
            "withdraw_publication",
            {
                "principal": PRINCIPAL,
                "country_id": "us",
                "user_report_id": USER_REPORT_ID,
            },
        ),
    ]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", PUBLICATION_PATH),
        ("GET", PUBLICATION_PATH),
        ("PATCH", PUBLICATION_PATH),
        ("DELETE", PUBLICATION_PATH),
        ("POST", f"{PUBLICATION_PATH}/versions"),
    ],
)
def test_the_owner_routes_need_a_credential(method: str, path: str) -> None:
    client, publications, user_types = _client(require_user=None)

    response = client.request(method, f"{path}?country_id=us", json={})

    assert response.status_code == 401
    assert publications.calls == []
    assert user_types.calls == []


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UserReportNotFoundError("no saved report"), 404),
        (PublicationNotFoundError("not published"), 404),
        (PublicationRunNotFoundError("not one of its runs"), 404),
        (PublicationExistsError("already published"), 409),
        (UnpublishableUserReportError("names only a v1 report"), 409),
        (PublicationRunNotSucceededError("still running"), 409),
        (PublicationRunAlreadyShownError("already shown"), 409),
        (PublicationHouseholdNotFoundError("not on the report"), 404),
        (PublicationCalculationNotFoundError("not of its run"), 404),
        (PublicationCalculationUnusableError("still pending"), 409),
        (PublicationChartHouseholdMissingError("names no household"), 409),
    ],
)
def test_the_services_refusals_answer_their_status(
    error: Exception, status: int
) -> None:
    publications = RecordingService()
    publications.error = error
    client, _publications, _user_types = _client(publications)

    response = client.post(
        f"{PUBLICATION_PATH}?country_id=us", json=publication_body(RUN_ID)
    )

    assert response.status_code == status
    assert response.json()["message"] == str(error)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", PUBLICATION_PATH, publication_body(RUN_ID, author_ids=["Ada"])),
        ("POST", PUBLICATION_PATH, without_run(publication_body(RUN_ID))),
        ("POST", PUBLICATION_PATH, publication_body(RUN_ID, slug="Child tax")),
        ("PATCH", PUBLICATION_PATH, {"slug": None}),
        ("PATCH", PUBLICATION_PATH, {"slug": "child--tax"}),
        (
            "PATCH",
            PUBLICATION_PATH,
            {"content": [{**HALF_WIDTH_CARD, "side_text": None}]},
        ),
        ("PATCH", PUBLICATION_PATH, {"summary": None}),
        ("PATCH", PUBLICATION_PATH, {"run_id": str(RUN_ID)}),
        ("POST", f"{PUBLICATION_PATH}/versions", {"run_id": "615"}),
        ("POST", f"{PUBLICATION_PATH}/versions", {}),
    ],
)
def test_a_malformed_body_is_refused(
    method: str, path: str, body: dict[str, Any]
) -> None:
    client, publications, _user_types = _client()

    response = client.request(method, f"{path}?country_id=us", json=body)

    assert response.status_code == 422
    assert publications.calls == []


@pytest.mark.parametrize(
    "query",
    ["", "?country_id=xx", "?country_id=us&country_id=uk", "?country_id=us&user=1"],
)
def test_the_owner_routes_check_their_query(query: str) -> None:
    client, publications, _user_types = _client()

    response = client.get(f"{PUBLICATION_PATH}{query}")

    assert response.status_code == 422
    assert publications.calls == []


@pytest.mark.parametrize("character", ["m", "€"])
def test_a_page_of_the_largest_allowed_size_is_accepted(character: str) -> None:
    """The limits hold for Markdown of one-byte and three-byte characters."""
    client, publications, _user_types = _client()
    content = [
        output_block(
            f"card_{number}",
            width="half",
            side_text=character * 20_000,
            caption=character * 500,
        )
        for number in range(100)
    ]

    response = client.post(
        f"{PUBLICATION_PATH}?country_id=us",
        json=publication_body(RUN_ID, content=content),
    )

    assert response.status_code == 201
    assert len(publications.calls[0][1]["publication_input"].content) == 100


def test_an_edit_larger_than_the_shared_user_write_limit_is_accepted() -> None:
    """The edit takes its own 16 MiB limit, not the 256 KiB other writes have."""
    client, publications, _user_types = _client()
    content = [{"type": "markdown", "markdown": "m" * 20_000}] * 20
    body = json.dumps({"content": content}).encode()
    assert len(body) > MAXIMUM_USER_WRITE_REQUEST_BYTES

    response = client.patch(
        f"{PUBLICATION_PATH}?country_id=us",
        content=body,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 200
    assert len(publications.calls[0][1]["publication_input"].content) == 20


def test_a_body_over_sixteen_mebibytes_is_refused() -> None:
    client, publications, _user_types = _client()

    response = client.post(
        f"{PUBLICATION_PATH}?country_id=us",
        content=b"{" + b" " * (16 * 1024 * 1024) + b"}",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
    assert publications.calls == []


def test_a_publication_the_database_refuses_answers_a_conflict() -> None:
    """A write the database's keys refuse, behind the row locks, answers 409."""
    publications = RecordingService()
    publications.error = IntegrityError(
        "UPDATE published_reports", {}, Exception("duplicate key")
    )
    client, _publications, _user_types = _client(publications)

    response = client.post(
        f"{PUBLICATION_PATH}/versions?country_id=us", json={"run_id": str(RUN_ID)}
    )

    assert response.status_code == 409
    assert response.json()["message"] == "The record conflicts with stored state"


def test_repointing_a_published_saved_report_answers_a_conflict() -> None:
    user_reports = RecordingService()
    user_reports.error = PublishedUserReportRepointError(
        "Withdraw the published report first"
    )
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=lambda: user_reports
    )

    response = client.patch(
        f"/v2/user-reports/{USER_REPORT_ID}?country_id=us",
        json={"report_id": str(RUN_ID)},
    )

    assert response.status_code == 409
    assert response.json()["message"] == "Withdraw the published report first"


def _public_client(publications: RecordingService):
    # The default authenticator fails closed: no credential is ever accepted.
    client, _publications, user_types = _client(publications, require_user=None)
    return client, user_types


def _report_as_its_route_answers(published: PublishedReportRead) -> dict[str, Any]:
    """Return the report as GET /v2/reports/{id}?run_id= answers it."""
    response = report_route_client(
        reports=FakeReportService(report=published.report)
    ).get(f"/v2/reports/{published.report.id}?country_id=us&run_id={RUN_ID}")
    assert response.status_code == 200
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def test_anyone_reads_a_published_report_without_its_owner() -> None:
    published = _published_report()
    publications = RecordingService(published)
    client, user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_PATH}?country_id=us")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "item": {
                "id": str(USER_REPORT_ID),
                "slug": SLUG,
                "country_id": "us",
                "title": "Expanded child tax credit",
                "summary": "What a larger child tax credit costs.",
                "author_ids": ["nikhil-woodruff"],
                "tags": ["us"],
                "content": CONTENT,
                "show_past_versions": False,
                "saved_report": {
                    "source_note": "From the chat",
                    "validation": None,
                    "budget_window_years": None,
                    "baseline_reform": {"name": "Plan A"},
                    "archived": True,
                },
                "version": EXPECTED_VERSION,
                "versions": [EXPECTED_VERSION],
                "published_at": "2026-11-28T09:00:00Z",
                "updated_at": "2026-11-28T10:00:00Z",
                "report": _report_as_its_route_answers(published),
                "image": EXPECTED_IMAGE,
                "image_credit": None,
                "hide_header_image": False,
            }
        },
    }
    assert publications.calls == [
        (
            "get_published_report",
            {"country_id": "us", "user_report_id": USER_REPORT_ID, "run_id": None},
        )
    ]
    assert user_types.calls == []


def test_a_reader_names_the_run_to_read() -> None:
    publications = RecordingService(_published_report())
    client, _user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_PATH}?country_id=us&run_id={RUN_ID}")

    assert response.status_code == 200
    assert publications.calls[0][1]["run_id"] == RUN_ID


@pytest.mark.parametrize(
    "path",
    [
        PUBLIC_PATH,
        f"{PUBLIC_PATH}?country_id=xx",
        f"{PUBLIC_PATH}?country_id=us&run_id=615",
        f"{PUBLIC_PATH}?country_id=us&version_id={RUN_ID}",
        f"{PUBLIC_PATH}?country_id=us&run_id={RUN_ID}&run_id={USER_REPORT_ID}",
        "/v2/published-reports/615?country_id=us",
    ],
)
def test_the_public_read_checks_its_query_and_id(path: str) -> None:
    publications = RecordingService(_published_report())
    client, _user_types = _public_client(publications)

    response = client.get(path)

    assert response.status_code == 422
    assert publications.calls == []


@pytest.mark.parametrize(
    ("error", "status", "message"),
    [
        (PublishedReportNotFoundError("not published"), 404, "not published"),
        (PublishedVersionNotFoundError("no such version"), 404, "no such version"),
        (
            PublishedReportStorageError("down"),
            503,
            "V2 report storage is unavailable",
        ),
        (
            EconomyResultUnreadableError("bad rows"),
            500,
            "The report's stored result cannot be read",
        ),
    ],
)
def test_the_public_reads_failures_answer_their_status(
    error: Exception, status: int, message: str
) -> None:
    publications = RecordingService()
    publications.error = error
    client, _user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_PATH}?country_id=us")

    assert response.status_code == status
    assert response.json()["message"] == message


def test_published_reports_are_logged_with_reports() -> None:
    assert infer_route_group(PUBLIC_PATH) == "report"
    assert infer_route_group(PUBLICATION_PATH) == "report"


def test_openapi_documents_the_public_read_with_no_credential() -> None:
    client, _publications, _user_types = _client()

    paths = client.get("/v2/openapi.json").json()["paths"]

    public = paths["/v2/published-reports/{user_report_id}"]["get"]
    assert set(public["responses"]) == {"200", "404", "422", "500", "503"}
    assert [
        (parameter["name"], parameter["in"]) for parameter in public["parameters"]
    ] == [("user_report_id", "path"), ("country_id", "query"), ("run_id", "query")]
    owner = paths["/v2/user-reports/{association_id}/publication"]
    assert set(owner) == {"post", "get", "patch", "delete"}
    assert set(paths["/v2/user-reports/{association_id}/publication/versions"]) == {
        "post"
    }


def test_openapi_lists_each_owner_routes_own_failures() -> None:
    client, _publications, _user_types = _client()

    paths = client.get("/v2/openapi.json").json()["paths"]
    publication = paths["/v2/user-reports/{association_id}/publication"]
    versions = paths["/v2/user-reports/{association_id}/publication/versions"]

    for operation in (publication["post"], publication["patch"], versions["post"]):
        assert set(operation["responses"]) >= {"401", "403", "404", "413"}
        assert "author or admin" in operation["responses"]["403"]["description"]
    publish_conflicts = publication["post"]["responses"]["409"]["description"]
    move_conflicts = versions["post"]["responses"]["409"]["description"]
    assert "published already" in publish_conflicts
    assert "shown" not in publish_conflicts
    assert "shown" in move_conflicts
    assert "published already" not in move_conflicts
    assert "slug" not in move_conflicts
    edit_conflicts = publication["patch"]["responses"]["409"]["description"]
    for conflicts in (publish_conflicts, edit_conflicts):
        assert "another published report has the slug" in conflicts.lower()
    assert "published already" not in edit_conflicts
    page_run = "run is not one of its report's runs"
    edit_not_found = publication["patch"]["responses"]["404"]["description"]
    assert page_run not in edit_not_found
    assert page_run in versions["post"]["responses"]["404"]["description"]
    for operation in (publication["post"], publication["patch"], versions["post"]):
        not_found = operation["responses"]["404"]["description"]
        conflicts = operation["responses"]["409"]["description"]
        assert "a card names a household report that isn't on" in not_found
        assert "a calculation that isn't its run's" in not_found
        assert "a chart names no household" in conflicts
    for operation in (publication["get"], publication["delete"]):
        assert {"409", "413"}.isdisjoint(operation["responses"])
        assert "author" not in operation["responses"]["403"]["description"]
    for operation in (*publication.values(), versions["post"]):
        assert "400" not in operation["responses"]
        assert "v1" not in operation["responses"]["422"]["description"]


def test_openapi_shows_only_the_credit_as_nullable_in_an_edit() -> None:
    client, _publications, _user_types = _client()

    schemas = client.get("/v2/openapi.json").json()["components"]["schemas"]
    fields = schemas["PublicationPatchRequest"]["properties"]

    assert set(fields) == {
        "slug",
        "summary",
        "author_ids",
        "tags",
        "content",
        "show_past_versions",
        "image_credit",
        "hide_header_image",
    }
    nullable = {
        name
        for name, field in fields.items()
        if {"type": "null"} in field.get("anyOf", [field])
    }
    assert nullable == {"image_credit"}
    assert all("default" not in field for field in fields.values())
    assert schemas["PublicationPatchRequest"]["minProperties"] == 1


def test_openapi_shows_a_new_versions_content_without_null() -> None:
    client, _publications, _user_types = _client()

    schemas = client.get("/v2/openapi.json").json()["components"]["schemas"]
    version = schemas["PublicationVersionRequest"]

    assert set(version["properties"]) == {"run_id", "content"}
    assert version["required"] == ["run_id"]
    assert "minProperties" not in version
    content = version["properties"]["content"]
    assert content["type"] == "array"
    assert content["maxItems"] == 100
    assert {"anyOf", "default"}.isdisjoint(content)


def test_both_reads_answer_a_cards_household_and_chart() -> None:
    sides = {"baseline": str(uuid4()), "reform": None}
    cards = [
        output_block("budgetary_impact"),
        output_block(
            "household_earnings_chart",
            household={
                "report_id": str(uuid4()),
                "run_id": str(uuid4()),
                "name": "Married couple, two children",
            },
            chart={
                "variable": "marginal_tax_rate",
                "across_earnings": sides,
                "at_own_earnings": None,
            },
        ),
    ]
    blocks: list[MarkdownBlock | OutputBlock] = [
        OutputBlock.model_validate(card) for card in cards
    ]
    owner_client, _publications, _user_types = _client(
        RecordingService(replace(_publication(), content=blocks))
    )
    public_client, _public_user_types = _public_client(
        RecordingService(replace(_published_report(), content=blocks))
    )

    owner = owner_client.get(f"{PUBLICATION_PATH}?country_id=us")
    public = public_client.get(f"{PUBLIC_PATH}?country_id=us")

    assert owner.json()["result"]["item"]["content"] == cards
    assert public.json()["result"]["item"]["content"] == cards


def test_the_owner_read_names_the_card_image() -> None:
    publications = RecordingService(replace(_publication(), image=IMAGE))
    client, _publications, _user_types = _client(publications)

    response = client.get(f"{PUBLICATION_PATH}?country_id=us")

    assert response.status_code == 200
    assert response.json()["result"]["item"]["image"] == EXPECTED_IMAGE


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", PUBLICATION_PATH, publication_body(RUN_ID)),
        ("PATCH", PUBLICATION_PATH, {"show_past_versions": True}),
        ("POST", f"{PUBLICATION_PATH}/versions", {"run_id": str(RUN_ID)}),
    ],
)
def test_the_answers_of_the_page_writes_name_the_card_image(
    method: str, path: str, body: dict[str, Any]
) -> None:
    publications = RecordingService(replace(_publication(), image=IMAGE))
    client, _publications, _user_types = _client(publications)

    response = client.request(method, f"{path}?country_id=us", json=body)

    assert response.status_code in {200, 201}
    assert response.json()["result"]["item"]["image"] == EXPECTED_IMAGE


def test_the_public_read_of_a_page_without_a_card_image_gives_null() -> None:
    publications = RecordingService(replace(_published_report(), image=None))
    client, _user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_PATH}?country_id=us")

    assert response.status_code == 200
    assert response.json()["result"]["item"]["image"] is None


CREDIT = "Photo: Jane Doe / Unsplash"


def test_the_author_publishes_a_credit_and_shows_the_picture_only_on_its_card() -> None:
    publications = RecordingService(
        replace(_publication(), image_credit=CREDIT, hide_header_image=True)
    )
    client, _publications, _user_types = _client(publications)

    published = client.post(
        f"{PUBLICATION_PATH}?country_id=us",
        json=publication_body(RUN_ID, image_credit=CREDIT, hide_header_image=True),
    )
    read = client.get(f"{PUBLICATION_PATH}?country_id=us")

    assert published.status_code == 201
    for response in (published, read):
        item = response.json()["result"]["item"]
        assert (item["image_credit"], item["hide_header_image"]) == (CREDIT, True)
    publication_input = publications.calls[0][1]["publication_input"]
    assert publication_input.image_credit == CREDIT
    assert publication_input.hide_header_image is True


def test_an_edit_removes_the_credit_with_null() -> None:
    client, publications, _user_types = _client()

    response = client.patch(
        f"{PUBLICATION_PATH}?country_id=us", json={"image_credit": None}
    )

    assert response.status_code == 200
    assert response.json()["result"]["item"]["image_credit"] is None
    edit = publications.calls[0][1]["publication_input"]
    assert edit.model_fields_set == {"image_credit"}
    assert edit.image_credit is None


@pytest.mark.parametrize(
    "body",
    [
        {"hide_header_image": None},
        {"hide_header_image": "yes"},
        {"image_credit": "c" * 301},
        {"image_credit": "Photo:\nJane Doe"},
    ],
)
def test_an_edit_refuses_a_malformed_credit_or_setting(body: dict[str, Any]) -> None:
    client, publications, _user_types = _client()

    response = client.patch(f"{PUBLICATION_PATH}?country_id=us", json=body)

    assert response.status_code == 422
    assert publications.calls == []


def test_anyone_reads_the_credit_and_where_the_picture_shows() -> None:
    publications = RecordingService(
        replace(_published_report(), image_credit=CREDIT, hide_header_image=True)
    )
    client, _user_types = _public_client(publications)

    response = client.get(f"{PUBLIC_PATH}?country_id=us")

    assert response.status_code == 200
    item = response.json()["result"]["item"]
    assert (item["image_credit"], item["hide_header_image"]) == (CREDIT, True)

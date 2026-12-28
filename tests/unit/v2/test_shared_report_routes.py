"""Native FastAPI contract tests for reading a saved report by its link."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from policyengine_api.migration_flags import infer_route_group
from policyengine_api.services.v2.user_reports.types import (
    SharedBaselineReformRead,
    SharedReportHouseholdRead,
    SharedUserReportRead,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)
from tests.unit.v2.user_route_support import (
    CREATED_AT,
    RecordingService,
    user_route_client,
)

REPORT_ASSOCIATION_ID = UUID("00000000-0000-0000-0000-000000000063")
SHARED_PATH = f"/v2/shared-reports/{REPORT_ASSOCIATION_ID}"
FIRST_LINK_ID = UUID("00000000-0000-0000-0000-000000000071")
SECOND_LINK_ID = UUID("00000000-0000-0000-0000-000000000072")
FIRST_HOUSEHOLD_REPORT_ID = UUID("00000000-0000-0000-0000-000000000073")
SECOND_HOUSEHOLD_REPORT_ID = UUID("00000000-0000-0000-0000-000000000074")
FIRST_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-000000000075")
SECOND_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-000000000076")
FIRST_RUN_ID = UUID("00000000-0000-0000-0000-000000000077")
SECOND_RUN_ID = UUID("00000000-0000-0000-0000-000000000078")
LAST_RUN_AT = datetime(2026, 2, 1, 12, tzinfo=UTC)
# A reform's change that grows with CPI-U from 2027, as the saved report keeps it.
GROWTH_SETTINGS = {
    "path": "gov.irs.credits.ctc.refundable.individual_max",
    "growth": "gov.bls.cpi.cpi_u",
    "growth_start": 2027,
}


def _shared_report_read() -> SharedUserReportRead:
    return SharedUserReportRead(
        id=REPORT_ASSOCIATION_ID,
        country_id="us",
        report_id=None,
        legacy_report_id=615,
        name="CTC report",
        source_note="from chat",
        provisions=[GROWTH_SETTINGS],
        validation=None,
        budget_window_years=10,
        baseline_reform=SharedBaselineReformRead(name="Current plan"),
        last_run_at=LAST_RUN_AT,
        current_run_id=None,
        owner_chooses_run=False,
        archived=True,
        created_at=CREATED_AT,
        updated_at=CREATED_AT + timedelta(seconds=1),
    )


def _shared_client(reports: RecordingService):
    # The default authenticator fails closed: no credential is ever accepted.
    client, _flask_calls = user_route_client(
        require_user=None,
        v2_user_report_service_factory=lambda: reports,
    )
    return client


def test_anyone_reads_a_saved_report_by_its_link_without_the_owner() -> None:
    reports = RecordingService(_shared_report_read())
    client = _shared_client(reports)

    shared = client.get(f"{SHARED_PATH}?country_id=us")
    owner_read = client.get(f"/v2/user-reports/{REPORT_ASSOCIATION_ID}?country_id=us")

    assert shared.status_code == 200
    assert shared.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "item": {
                "id": str(REPORT_ASSOCIATION_ID),
                "country_id": "us",
                "report_id": None,
                "legacy_report_id": 615,
                "name": "CTC report",
                "source_note": "from chat",
                "provisions": [GROWTH_SETTINGS],
                "validation": None,
                "budget_window_years": 10,
                "baseline_reform": {"name": "Current plan"},
                "last_run_at": "2026-02-01T12:00:00Z",
                "current_run_id": None,
                "owner_chooses_run": False,
                "archived": True,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:01Z",
                "households": [],
            }
        },
    }
    assert reports.calls == [
        (
            "get_shared_user_report",
            {"country_id": "us", "association_id": REPORT_ASSOCIATION_ID},
        )
    ]
    # The owner's own routes still need a credential.
    assert owner_read.status_code == 401


def test_the_shared_read_lists_the_linked_households_without_their_owner() -> None:
    """Each household link gives its household report and run, not the owner's rows."""
    linked = replace(
        _shared_report_read(),
        households=(
            SharedReportHouseholdRead(
                id=FIRST_LINK_ID,
                name="Family of four",
                year=2026,
                report_id=FIRST_HOUSEHOLD_REPORT_ID,
                household_id=FIRST_HOUSEHOLD_ID,
                current_run_id=FIRST_RUN_ID,
            ),
            SharedReportHouseholdRead(
                id=SECOND_LINK_ID,
                name=None,
                year=2027,
                report_id=SECOND_HOUSEHOLD_REPORT_ID,
                household_id=SECOND_HOUSEHOLD_ID,
                current_run_id=SECOND_RUN_ID,
            ),
        ),
    )
    client = _shared_client(RecordingService(linked))

    response = client.get(f"{SHARED_PATH}?country_id=us")

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["households"] == [
        {
            "id": str(FIRST_LINK_ID),
            "name": "Family of four",
            "year": 2026,
            "report_id": str(FIRST_HOUSEHOLD_REPORT_ID),
            "household_id": str(FIRST_HOUSEHOLD_ID),
            "current_run_id": str(FIRST_RUN_ID),
        },
        {
            "id": str(SECOND_LINK_ID),
            "name": None,
            "year": 2027,
            "report_id": str(SECOND_HOUSEHOLD_REPORT_ID),
            "household_id": str(SECOND_HOUSEHOLD_ID),
            "current_run_id": str(SECOND_RUN_ID),
        },
    ]


def test_openapi_documents_the_shared_reads_households() -> None:
    client = _shared_client(RecordingService(_shared_report_read()))

    schema = client.get("/v2/openapi.json").json()
    operation = schema["paths"]["/v2/shared-reports/{association_id}"]["get"]
    report_schema = schema["components"]["schemas"]["SharedUserReportItem"]
    household_schema = schema["components"]["schemas"]["SharedReportHouseholdItem"]

    assert "households" in report_schema["required"]
    assert report_schema["properties"]["households"]["items"] == {
        "$ref": "#/components/schemas/SharedReportHouseholdItem"
    }
    assert set(household_schema["properties"]) == {
        "id",
        "name",
        "year",
        "report_id",
        "household_id",
        "current_run_id",
    }
    assert "households lists" in operation["description"]
    assert "while its owner shows them" in operation["description"]
    assert "empty otherwise" in operation["description"]


def test_a_link_to_no_saved_report_is_not_found() -> None:
    reports = RecordingService()
    reports.error = UserReportNotFoundError(
        f"user-report association {REPORT_ASSOCIATION_ID} was not found"
    )
    client = _shared_client(reports)

    response = client.get(f"{SHARED_PATH}?country_id=uk")

    assert response.status_code == 404
    assert response.json()["status"] == "error"
    assert reports.calls[0][1]["country_id"] == "uk"


@pytest.mark.parametrize(
    "path",
    [
        SHARED_PATH,
        f"{SHARED_PATH}?country_id=us&user_id=00000000-0000-0000-0000-000000000070",
        f"{SHARED_PATH}?country_id=us&country_id=uk",
        f"{SHARED_PATH}?country_id=xx",
        "/v2/shared-reports/615?country_id=us",
    ],
)
def test_shared_report_queries_and_ids_are_validated(path: str) -> None:
    reports = RecordingService(_shared_report_read())
    client = _shared_client(reports)

    response = client.get(path)

    assert response.status_code == 422
    assert reports.calls == []


def test_shared_reports_are_logged_with_reports() -> None:
    assert infer_route_group(SHARED_PATH) == "report"


def test_openapi_documents_the_shared_read_without_security() -> None:
    client = _shared_client(RecordingService(_shared_report_read()))

    operation = client.get("/v2/openapi.json").json()["paths"][
        "/v2/shared-reports/{association_id}"
    ]["get"]

    assert "security" not in operation
    assert set(operation["responses"]) == {"200", "404", "422", "500", "503"}
    assert [parameter["name"] for parameter in operation["parameters"]] == [
        "association_id",
        "country_id",
    ]

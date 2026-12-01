"""Read one year of a v2 budget window as an economy report, over stand-in services.

``GET /v2/reports/{report_id}?year=`` answers the year's report run of the
window run a read picks, as an economy report item; without ``year`` the read
is unchanged.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from policyengine_api.libs.user_auth import UNAUTHENTICATED_USER_HEADER
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    NotABudgetWindowError,
)
from tests.unit.v2.budget_window_report_support import (
    BUDGET_WINDOW_REPORT_ID,
    BUDGET_WINDOW_RUN_ID,
)
from tests.unit.v2.stored_report_support import (
    REPORT_RUN_ID,
    FakeReportService,
    report_read,
    report_route_client,
)
from tests.unit.v2.test_report_create_routes import (
    ROUTE_SUPPORT_LOGGER,
    enabled_route_support_logger,  # noqa: F401  # a fixture, used by name
    logged_events,
)

YEAR_PATH = f"/v2/reports/{BUDGET_WINDOW_REPORT_ID}?country_id=us"


def test_a_year_is_read_through_the_year_read_as_an_economy_item() -> None:
    service = FakeReportService(
        report=report_read(id=BUDGET_WINDOW_REPORT_ID, year=2027)
    )

    response = report_route_client(reports=service).get(f"{YEAR_PATH}&year=2027")

    assert response.status_code == 200, response.text
    item = response.json()["result"]["item"]
    assert (item["kind"], item["id"], item["year"]) == (
        "economy",
        str(BUDGET_WINDOW_REPORT_ID),
        2027,
    )
    assert item["run"]["id"] == str(REPORT_RUN_ID)
    assert item["result"] is not None
    assert service.calls == [
        (
            "get_budget_window_year",
            {
                "country_id": "us",
                "report_id": BUDGET_WINDOW_REPORT_ID,
                "year": 2027,
                "run_id": None,
            },
        )
    ]


def test_a_year_read_passes_the_window_run_named() -> None:
    service = FakeReportService(report=report_read(id=BUDGET_WINDOW_REPORT_ID))

    response = report_route_client(reports=service).get(
        f"{YEAR_PATH}&year=2026&run_id={BUDGET_WINDOW_RUN_ID}"
    )

    assert response.status_code == 200, response.text
    assert service.calls[0][1]["run_id"] == BUDGET_WINDOW_RUN_ID


def test_a_year_read_names_the_requesting_user() -> None:
    browser_id = uuid4()
    service = FakeReportService(report=report_read(id=BUDGET_WINDOW_REPORT_ID))

    response = report_route_client(reports=service).get(
        f"{YEAR_PATH}&year=2026",
        headers={UNAUTHENTICATED_USER_HEADER: str(browser_id)},
    )

    assert response.status_code == 200, response.text
    assert service.requesters == [UnauthenticatedPrincipal(user_id=browser_id)]


def test_a_read_without_a_year_reads_the_report_as_before() -> None:
    service = FakeReportService()

    response = report_route_client(reports=service).get(YEAR_PATH)

    assert response.status_code == 200, response.text
    assert [name for name, _ in service.calls] == ["get_report"]


def test_a_year_outside_the_window_answers_404_with_its_message() -> None:
    message = (
        f"Report {BUDGET_WINDOW_REPORT_ID}'s budget window covers 2026 to 2027, "
        "not 2028"
    )
    service = FakeReportService(error=BudgetWindowYearNotFoundError(message))

    response = report_route_client(reports=service).get(f"{YEAR_PATH}&year=2028")

    assert response.status_code == 404
    assert response.json() == {"status": "error", "message": message}


def test_a_year_of_a_report_that_is_not_a_budget_window_answers_422() -> None:
    message = (
        f"Report {BUDGET_WINDOW_REPORT_ID} is an economy report, not a budget "
        "window, so it has no year 2026"
    )
    service = FakeReportService(error=NotABudgetWindowError(message))

    response = report_route_client(reports=service).get(f"{YEAR_PATH}&year=2026")

    assert response.status_code == 422
    assert response.json() == {"status": "error", "message": message}


@pytest.mark.parametrize(
    "year_query",
    [
        "year=1899",
        "year=2201",
        "year=2027.5",
        "year=2027.0",
        "year=next",
        "year=",
        "year=2026&year=2027",
    ],
    ids=[
        "before-1900",
        "after-2200",
        "fraction",
        "decimal",
        "word",
        "empty",
        "repeated",
    ],
)
def test_a_malformed_year_is_refused_before_the_service(year_query: str) -> None:
    service = FakeReportService()

    response = report_route_client(reports=service).get(f"{YEAR_PATH}&{year_query}")

    assert response.status_code == 422, response.text
    assert service.calls == []


def test_openapi_declares_the_optional_year_query() -> None:
    document = report_route_client(reports=FakeReportService()).get("/v2/openapi.json")

    operation = document.json()["paths"]["/v2/reports/{report_id}"]["get"]
    year_parameter = next(
        parameter
        for parameter in operation["parameters"]
        if parameter["name"] == "year"
    )
    assert year_parameter["in"] == "query"
    assert year_parameter["required"] is False
    integer_schema = next(
        schema
        for schema in year_parameter["schema"]["anyOf"]
        if schema.get("type") == "integer"
    )
    assert (integer_schema["minimum"], integer_schema["maximum"]) == (1900, 2200)
    assert {"type": "null"} in year_parameter["schema"]["anyOf"]


@pytest.mark.usefixtures("enabled_route_support_logger")
@pytest.mark.parametrize(
    "refusal",
    [
        BudgetWindowYearNotFoundError("Report's budget window covers 2026 to 2027"),
        NotABudgetWindowError("Report is an economy report, not a budget window"),
    ],
    ids=["outside-the-window", "not-a-window"],
)
def test_a_refused_year_is_the_callers_to_act_on_and_is_not_logged(
    caplog: pytest.LogCaptureFixture, refusal: Exception
) -> None:
    client = report_route_client(reports=FakeReportService(error=refusal))

    with caplog.at_level("ERROR", logger=ROUTE_SUPPORT_LOGGER):
        response = client.get(f"{YEAR_PATH}&year=2028")

    assert response.json()["message"] == str(refusal)
    assert logged_events(caplog) == []


@pytest.mark.usefixtures("enabled_route_support_logger")
def test_a_window_run_lacking_the_year_answers_500_and_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = BudgetWindowResultUnreadableError(
        f"budget-window run {BUDGET_WINDOW_RUN_ID} has no report run for 2027"
    )
    client = report_route_client(reports=FakeReportService(error=error))

    with caplog.at_level("ERROR", logger=ROUTE_SUPPORT_LOGGER):
        response = client.get(f"{YEAR_PATH}&year=2027")

    assert response.status_code == 500
    assert response.json() == {
        "status": "error",
        "message": "The report's stored result cannot be read",
    }
    assert logged_events(caplog) == ["v2_report_operation_failed"]

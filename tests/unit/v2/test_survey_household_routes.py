"""GET /v2/reports/{report_id}/survey-households, over a stand-in report service."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest

from policyengine_api.libs.user_auth import UNAUTHENTICATED_USER_HEADER
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.identity.validators import (
    StandardUserRequiresSignInError,
)
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputColumnMissingError,
    SimulationOutputGoneError,
    SimulationOutputStorageError,
    SimulationOutputUnreadableError,
)
from policyengine_api.services.v2.stored_reports.survey_households.types import (
    SurveyHouseholdColumns,
    SurveyHouseholdsRead,
)
from policyengine_api.services.v2.stored_reports.survey_households.validators import (
    ReportRunNotSucceededError,
    SurveyHouseholdsNotAvailableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    NotABudgetWindowError,
    ReportStorageError,
    StoredReportNotFoundError,
)
from tests.unit.v2.stored_report_support import (
    REPORT_ID,
    REPORT_RUN_ID,
    FakeReportService,
    report_route_client,
)
from tests.unit.v2.test_report_create_routes import (
    ROUTE_SUPPORT_LOGGER,
    logged_events,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.services.v2.identity.types import AccountPrincipal

PATH = f"/v2/reports/{REPORT_ID}/survey-households?country_id=us"
COLUMNS = {
    "household_weight": [1200.300048828125, 0.0],
    "household_count_people": [1, 4],
    "congressional_district_geoid": [601, 4804],
    "household_income_decile": [3, -1],
    "baseline_household_net_income": [30100.369140625, -512.25],
    "reform_household_net_income": [31100.619140625, 487.75],
}


def survey_households_read(household_columns: dict[str, Any]) -> SurveyHouseholdsRead:
    return SurveyHouseholdsRead(
        report_id=REPORT_ID,
        run_id=REPORT_RUN_ID,
        year=2026,
        households=SurveyHouseholdColumns(**household_columns),
    )


@dataclass
class FakeSurveyHouseholdService(FakeReportService):
    """Answer with ``survey_households`` or raise ``error``, recording each call."""

    survey_households: SurveyHouseholdsRead = field(
        default_factory=lambda: survey_households_read(COLUMNS)
    )

    def get_survey_households(
        self,
        *,
        country_id: str,
        report_id: UUID,
        run_id: UUID | None = None,
        year: int | None = None,
        requester: AccountPrincipal | None = None,
    ) -> SurveyHouseholdsRead:
        self.requesters.append(requester)
        self._answer(
            "get_survey_households",
            country_id=country_id,
            report_id=report_id,
            run_id=run_id,
            year=year,
        )
        return self.survey_households


def test_the_answer_gives_one_list_per_value_and_no_household_id() -> None:
    service = FakeSurveyHouseholdService()

    response = report_route_client(reports=service).get(PATH)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "report_id": str(REPORT_ID),
            "run_id": str(REPORT_RUN_ID),
            "year": 2026,
            "household_count": 2,
            **COLUMNS,
        },
    }
    assert service.calls == [
        (
            "get_survey_households",
            {
                "country_id": "us",
                "report_id": REPORT_ID,
                "run_id": None,
                "year": None,
            },
        )
    ]
    assert service.requesters == [None]


def test_the_run_the_year_and_the_requesting_user_reach_the_service() -> None:
    service = FakeSurveyHouseholdService()
    browser_id = uuid4()

    response = report_route_client(reports=service).get(
        f"{PATH}&run_id={REPORT_RUN_ID}&year=2027",
        headers={UNAUTHENTICATED_USER_HEADER: str(browser_id)},
    )

    assert response.status_code == 200, response.text
    ((_, arguments),) = service.calls
    assert (arguments["run_id"], arguments["year"]) == (REPORT_RUN_ID, 2027)
    assert service.requesters == [UnauthenticatedPrincipal(user_id=browser_id)]


def test_a_long_answer_is_compressed() -> None:
    households = survey_households_read(
        {name: values * 200 for name, values in COLUMNS.items()}
    )
    service = FakeSurveyHouseholdService(survey_households=households)

    response = report_route_client(reports=service).get(
        PATH, headers={"Accept-Encoding": "gzip"}
    )

    assert response.headers["Content-Encoding"] == "gzip"
    assert response.json()["result"]["household_count"] == 400


@pytest.mark.parametrize(
    ("refusal", "status_code", "code"),
    [
        (
            SurveyHouseholdsNotAvailableError("Only US nationwide reports"),
            422,
            "survey_households_not_available",
        ),
        (
            SimulationOutputColumnMissingError("household_weight"),
            422,
            "survey_households_not_available",
        ),
        (
            ReportRunNotSucceededError("The run is pending"),
            409,
            "report_run_not_succeeded",
        ),
        (
            SimulationOutputGoneError("The file no longer exists"),
            410,
            "simulation_output_gone",
        ),
    ],
)
def test_a_refusal_names_its_reason_with_a_code_and_is_no_logged_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    refusal: Exception,
    status_code: int,
    code: str,
) -> None:
    # An Alembic test run in this process may have disabled the logger.
    monkeypatch.setattr(logging.getLogger(ROUTE_SUPPORT_LOGGER), "disabled", False)
    service = FakeSurveyHouseholdService(error=refusal)

    response = report_route_client(reports=service).get(PATH)

    assert response.status_code == status_code
    assert response.json() == {
        "status": "error",
        "message": str(refusal),
        "code": code,
    }
    assert logged_events(caplog) == []


@pytest.mark.parametrize(
    ("failure", "status_code", "message"),
    [
        (StoredReportNotFoundError("Report not found"), 404, "Report not found"),
        (NotABudgetWindowError("It has no year 2026"), 422, "It has no year 2026"),
        (
            SimulationOutputUnreadableError("a detail"),
            500,
            "The report's stored result cannot be read",
        ),
        (
            SimulationOutputStorageError("a detail"),
            503,
            "V2 report storage is unavailable",
        ),
        (ReportStorageError("a detail"), 503, "V2 report storage is unavailable"),
    ],
)
def test_other_failures_are_answered_as_a_report_reads_are(
    failure: Exception, status_code: int, message: str
) -> None:
    service = FakeSurveyHouseholdService(error=failure)

    response = report_route_client(reports=service).get(PATH)

    assert response.status_code == status_code
    assert response.json() == {"status": "error", "message": message}


def test_a_browser_credential_naming_a_signed_in_user_is_refused() -> None:
    service = FakeSurveyHouseholdService(
        error=StandardUserRequiresSignInError("Sign in")
    )

    response = report_route_client(reports=service).get(
        PATH, headers={UNAUTHENTICATED_USER_HEADER: str(uuid4())}
    )

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_a_failed_download_is_logged_with_what_caused_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # An Alembic test run in this process may have disabled the logger.
    monkeypatch.setattr(logging.getLogger(ROUTE_SUPPORT_LOGGER), "disabled", False)
    refused = PermissionError("a detail")
    retried = TimeoutError("another detail")
    retried.__cause__ = refused
    failure = SimulationOutputStorageError("the last detail")
    failure.__cause__ = retried
    service = FakeSurveyHouseholdService(error=failure)

    response = report_route_client(reports=service).get(PATH)

    assert response.status_code == 503
    (record,) = [
        record for record in caplog.records if record.name == ROUTE_SUPPORT_LOGGER
    ]
    attributes = record.policyengine_attributes
    assert attributes["error_type"] == "SimulationOutputStorageError"
    assert (
        attributes["error.cause_types"]
        == "builtins.TimeoutError, builtins.PermissionError"
    )


def test_openapi_describes_each_coded_refusal() -> None:
    document = (
        report_route_client(reports=FakeSurveyHouseholdService())
        .get("/v2/openapi.json")
        .json()
    )

    operation = document["paths"]["/v2/reports/{report_id}/survey-households"]["get"]
    schemas = {
        status_code: response["content"]["application/json"]["schema"]
        for status_code, response in operation["responses"].items()
    }
    coded = {"$ref": "#/components/schemas/V2CodedErrorResponse"}
    uncoded = {"$ref": "#/components/schemas/V2ErrorResponse"}
    assert schemas["200"] == {"$ref": "#/components/schemas/SurveyHouseholdsResponse"}
    assert (schemas["409"], schemas["410"]) == (coded, coded)
    assert schemas["422"]["anyOf"] == [coded, uncoded]
    assert (schemas["500"], schemas["503"]) == (uncoded, uncoded)

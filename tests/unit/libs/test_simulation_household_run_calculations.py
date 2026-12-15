"""Ask the simulation service for extra calculations of a household report's run.

API v1 posts the variables, and any axes, to the simulation service's
``POST /reports/{report_id}/runs/{report_run_id}/household-calculations``.
The service finds each side's calculation of the same variables and axes
that hasn't failed, or creates and starts one, and answers 201 naming them.
These tests check the request and how each of the service's answers is read.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import httpx
import pytest

from policyengine_api.libs.simulation_reports import SimulationServiceReportClient
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationAxis,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceAnswerUnreadableError,
    SimulationServiceConflictError,
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
)
from tests.fixtures.simulation_service_requests import installed_versions

SIMULATION_URL = "https://simulation.example.test"
ENVIRONMENT_VARIABLES = (
    "GATEWAY_AUTH_ISSUER",
    "GATEWAY_AUTH_AUDIENCE",
    "GATEWAY_AUTH_CLIENT_ID",
    "GATEWAY_AUTH_CLIENT_SECRET",
    "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE",
    "GATEWAY_AUTH_REQUIRED",
    "SIM_ENTRYPOINT",
    "OLD_SIMULATION_GATEWAY_URL",
    "SIMULATION_ENTRYPOINT_URL",
)
REPORT_ID = UUID("00000000-0000-0000-0000-00000000e001")
REPORT_RUN_ID = UUID("00000000-0000-0000-0000-00000000e002")
BASELINE_CALCULATION_ID = UUID("00000000-0000-0000-0000-00000000e003")
REFORM_CALCULATION_ID = UUID("00000000-0000-0000-0000-00000000e004")
OTHER_ID = UUID("00000000-0000-0000-0000-00000000e005")
VARIABLES = ("household_net_income", "marginal_tax_rate")
CALCULATIONS_PATH = f"/reports/{REPORT_ID}/runs/{REPORT_RUN_ID}/household-calculations"
# What the simulation service answers once it has found or created each side's
# calculation.
CALCULATIONS_CREATED = {
    "report_id": str(REPORT_ID),
    "report_run_id": str(REPORT_RUN_ID),
    "baseline": {
        "household_run_calculation_id": str(BASELINE_CALCULATION_ID),
        "simulation_run_id": "00000000-0000-0000-0000-00000000e006",
        "status": "pending",
    },
    "reform": {
        "household_run_calculation_id": str(REFORM_CALCULATION_ID),
        "simulation_run_id": "00000000-0000-0000-0000-00000000e007",
        "status": "succeeded",
    },
}
REQUEST_AGAIN = (
    "Request the same calculations again: an identical request finds those the "
    "simulation service created, rather than starting more."
)


@pytest.fixture(autouse=True)
def configured_simulation_service(monkeypatch):
    """Name the Cloud Run simulation service; set no gateway credentials."""
    for name in ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMULATION_ENTRYPOINT_URL", f"{SIMULATION_URL}/")
    monkeypatch.setenv("SIM_ENTRYPOINT", "old_gateway_direct")
    monkeypatch.setenv("OLD_SIMULATION_GATEWAY_URL", "https://old.example.test")


def calculations_input(**changes: Any) -> Any:
    """Return extra calculations of the report run, of ``VARIABLES``."""
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.simulation_service.types import (
        HouseholdRunCalculationsInput,
    )

    values: dict[str, Any] = {
        "country_id": "us",
        "report_id": REPORT_ID,
        "report_run_id": REPORT_RUN_ID,
        "variables": VARIABLES,
        "axes": None,
    }
    return HouseholdRunCalculationsInput(**{**values, **changes})


def created_calculations(reform_calculation_id: UUID | None) -> Any:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.simulation_service.types import (
        CreatedHouseholdRunCalculations,
    )

    return CreatedHouseholdRunCalculations(
        baseline_calculation_id=BASELINE_CALCULATION_ID,
        reform_calculation_id=reform_calculation_id,
    )


class ScriptedService:
    """The simulation service, answering every request with one scripted answer."""

    def __init__(
        self, status_code: int = 201, body: object = CALCULATIONS_CREATED
    ) -> None:
        self.status_code = status_code
        self.body = body
        self.requests: list[httpx.Request] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.body, bytes):
            return httpx.Response(self.status_code, content=self.body)
        return httpx.Response(self.status_code, json=self.body)

    def calculate(self, **changes: Any) -> Any:
        client = SimulationServiceReportClient.from_environment(
            transport=httpx.MockTransport(self.answer)
        )
        return client.create_household_run_calculations(calculations_input(**changes))


def test_the_variables_are_posted_to_the_runs_calculations_route() -> None:
    service = ScriptedService()

    service.calculate()

    (request,) = service.requests
    assert request.method == "POST"
    assert str(request.url) == f"{SIMULATION_URL}{CALCULATIONS_PATH}"
    assert json.loads(request.content) == {
        "variables": list(VARIABLES),
        **installed_versions("us"),
    }


def test_axes_are_sent_with_only_the_fields_the_caller_gave() -> None:
    service = ScriptedService()
    axes = [
        [HouseholdCalculationAxis(name="employment_income", count=3, min=0, max=9e4)],
        [
            HouseholdCalculationAxis(
                name="age", count=2, min=20, max=60, period="2026", index=1
            )
        ],
    ]

    service.calculate(axes=axes)

    (request,) = service.requests
    assert json.loads(request.content) == {
        "variables": list(VARIABLES),
        "axes": [
            [{"name": "employment_income", "count": 3, "min": 0, "max": 90000.0}],
            [
                {
                    "name": "age",
                    "count": 2,
                    "min": 20,
                    "max": 60,
                    "period": "2026",
                    "index": 1,
                }
            ],
        ],
        **installed_versions("us"),
    }


def test_the_path_names_the_report_and_its_run() -> None:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.libs.simulation_household_run_calculations import (
        household_run_calculations_path,
    )

    assert household_run_calculations_path(REPORT_ID, REPORT_RUN_ID) == (
        CALCULATIONS_PATH
    )


def test_the_answer_names_each_sides_calculation() -> None:
    assert ScriptedService().calculate() == created_calculations(REFORM_CALCULATION_ID)


def test_a_report_of_the_baseline_alone_names_no_reform_calculation() -> None:
    service = ScriptedService(body={**CALCULATIONS_CREATED, "reform": None})

    assert service.calculate() == created_calculations(None)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"report_id": str(REPORT_ID), "report_run_id": str(REPORT_RUN_ID)},
        {**CALCULATIONS_CREATED, "report_id": str(OTHER_ID)},
        {**CALCULATIONS_CREATED, "report_run_id": str(OTHER_ID)},
    ],
    ids=["not JSON", "no baseline", "another report", "another run"],
)
def test_a_created_answer_that_cannot_be_read_says_to_request_again(
    body: object,
) -> None:
    with pytest.raises(SimulationServiceAnswerUnreadableError) as raised:
        ScriptedService(201, body).calculate()

    assert str(raised.value) == (
        "The simulation service answered that it found or created the extra "
        f"calculations, but its answer could not be read. {REQUEST_AGAIN}"
    )


@pytest.mark.parametrize(
    "code",
    ["report_run_failed", "report_run_not_current", "rerun_not_supported"],
)
def test_a_conflict_is_passed_on_with_its_code_and_reason(code: str) -> None:
    service = ScriptedService(409, {"code": code, "detail": "Re-run the report."})

    with pytest.raises(SimulationServiceConflictError) as raised:
        service.calculate()

    assert str(raised.value) == (
        "The simulation service will not calculate this run now "
        f"({code}): Re-run the report."
    )
    assert raised.value.run_id is None


def test_a_conflict_that_cannot_be_read_is_the_service_unavailable() -> None:
    with pytest.raises(SimulationServiceUnavailableError) as raised:
        ScriptedService(409, b"not json").calculate()

    assert str(raised.value) == "The simulation service answered 409 unreadably."


@pytest.mark.parametrize(
    ("status_code", "body"),
    [
        (
            422,
            {
                "code": "household_calculations_not_available",
                "detail": "Report is not a household report.",
            },
        ),
        (400, {"code": "unknown_dynamic", "detail": "Report is not a household."}),
    ],
    ids=["422", "400 naming a row the report names"],
)
def test_a_refusal_of_the_stored_report_is_an_invalid_request(
    status_code: int, body: dict[str, str]
) -> None:
    with pytest.raises(SimulationServiceInvalidRequestError) as raised:
        ScriptedService(status_code, body).calculate()

    assert str(raised.value) == (
        f"The simulation service cannot calculate this run ({body['code']}): "
        f"{body['detail']}"
    )


def test_a_refusal_of_the_services_own_state_is_the_service_unavailable() -> None:
    service = ScriptedService(
        400, {"code": "unknown_catalog_version", "detail": "Not deployed."}
    )

    with pytest.raises(SimulationServiceUnavailableError) as raised:
        service.calculate()

    assert str(raised.value) == (
        "The simulation service refused to calculate this run "
        "(unknown_catalog_version): Not deployed."
    )


@pytest.mark.parametrize(
    ("status_code", "body", "status_and_code"),
    [
        (
            503,
            {"code": "manifest_unavailable", "detail": "x"},
            "503 manifest_unavailable",
        ),
        (
            404,
            {"code": "unknown_report_run", "detail": "x"},
            "404 unknown_report_run",
        ),
        (429, b"", "429"),
    ],
    ids=["readable 503", "404", "429"],
)
def test_an_answer_sent_before_anything_was_written_is_the_service_unavailable(
    status_code: int, body: object, status_and_code: str
) -> None:
    with pytest.raises(SimulationServiceUnavailableError) as raised:
        ScriptedService(status_code, body).calculate()

    assert str(raised.value) == (
        f"The simulation service is unavailable ({status_and_code})."
    )


def test_its_failure_may_follow_created_calculations() -> None:
    service = ScriptedService(500, {"code": "internal_error", "detail": "x"})

    with pytest.raises(SimulationServiceInternalError) as raised:
        service.calculate()

    assert str(raised.value) == (
        "The simulation service may have created the extra calculations, but it "
        f"failed (500 internal_error). {REQUEST_AGAIN}"
    )


@pytest.mark.parametrize(
    ("status_code", "body", "message"),
    [
        (
            502,
            b"",
            "The simulation service may have received the request, but its "
            f"answer was lost (a proxy answered 502 in its place). {REQUEST_AGAIN}",
        ),
        (
            503,
            b"<html>Service Unavailable</html>",
            "The simulation service may have created the extra calculations, but "
            f"it failed (503). {REQUEST_AGAIN}",
        ),
        (
            299,
            b"",
            "The simulation service may have created the extra calculations, but "
            f"it failed (299). {REQUEST_AGAIN}",
        ),
    ],
    ids=["a proxy's 502", "a front end's 503", "an unexpected status"],
)
def test_an_answer_that_may_follow_created_calculations_is_unreadable(
    status_code: int, body: object, message: str
) -> None:
    with pytest.raises(SimulationServiceAnswerUnreadableError) as raised:
        ScriptedService(status_code, body).calculate()

    assert str(raised.value) == message

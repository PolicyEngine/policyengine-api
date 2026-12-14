"""Create household reports through the simulation service's ``POST /reports``.

A household report goes to the same route as an economy report and is
answered the same way, so these tests check its request body and a sample of
the answers; ``test_simulation_reports`` checks every answer.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from policyengine_api.libs.simulation_reports import (
    REPORTS_PATH,
    household_report_request,
)
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdReportCreationInput,
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
    SubmittedReport,
)
from tests.fixtures.simulation_service_requests import installed_versions
from tests.unit.libs.test_simulation_reports import (
    DYNAMIC_ID,
    ENVIRONMENT_VARIABLES,
    POLICY_ID,
    REPORT_CREATED,
    REPORT_ID,
    REPORT_RUN_ID,
    SIMULATION_URL,
    RecordingService,
)

HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000b101")
OTHER_DYNAMIC_ID = UUID("00000000-0000-0000-0000-00000000b102")
ASSUMED_PARAMETER = "gov.simulation.labour_supply_responses.income_elasticity"


@pytest.fixture(autouse=True)
def configured_simulation_service(monkeypatch):
    """Name the Cloud Run simulation service; set no gateway credentials."""
    for name in ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMULATION_ENTRYPOINT_URL", f"{SIMULATION_URL}/")


def household_report_input(**changes: Any) -> HouseholdReportCreationInput:
    values: dict[str, Any] = {
        "country_id": "uk",
        "kind": "household",
        "label": "My household under the reform",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {},
        "reform": {"policy_id": str(POLICY_ID)},
    }
    return HouseholdReportCreationInput.model_validate({**values, **changes})


def test_a_household_report_is_posted_and_the_created_report_returned() -> None:
    service = RecordingService()

    submitted = service.client().submit_household_report(
        household_report_input(description="Doubles the credit")
    )

    assert submitted == SubmittedReport(
        report_id=REPORT_ID, report_run_id=REPORT_RUN_ID
    )
    (request,) = service.requests
    assert request.method == "POST"
    assert str(request.url) == f"{SIMULATION_URL}{REPORTS_PATH}"
    assert service.sent_body() == {
        "country": "uk",
        "report_type": "household",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {"policy_id": None},
        "reform": {"policy_id": str(POLICY_ID)},
        **installed_versions("uk"),
    }


def test_a_report_of_the_baseline_alone_sends_a_null_reform() -> None:
    body = household_report_input(
        baseline={"policy_id": str(POLICY_ID)},
        reform=None,
    )

    assert household_report_request(body) == {
        "country": "uk",
        "report_type": "household",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {"policy_id": str(POLICY_ID)},
        "reform": None,
    }


def test_each_sides_dynamic_is_sent_with_its_policy() -> None:
    # A report has one set of model assumptions (C1 · 35's Q5), but each side
    # names its own dynamic, as for an economy report.
    body = household_report_input(
        baseline={"dynamic_id": str(DYNAMIC_ID)},
        reform={"policy_id": str(POLICY_ID), "dynamic_id": str(OTHER_DYNAMIC_ID)},
    )

    assert household_report_request(body) == {
        "country": "uk",
        "report_type": "household",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {"policy_id": None, "dynamic_id": str(DYNAMIC_ID)},
        "reform": {"policy_id": str(POLICY_ID), "dynamic_id": str(OTHER_DYNAMIC_ID)},
    }


def test_a_side_without_a_dynamic_leaves_it_out() -> None:
    # The simulation service before it took a dynamic refuses any side naming
    # the field, so a null one is not sent.
    body = household_report_input(
        baseline={"policy_id": None, "dynamic_id": None},
        reform={"policy_id": str(POLICY_ID), "dynamic_id": str(DYNAMIC_ID)},
    )

    request = household_report_request(body)

    assert request["baseline"] == {"policy_id": None}
    assert request["reform"] == {
        "policy_id": str(POLICY_ID),
        "dynamic_id": str(DYNAMIC_ID),
    }


def test_a_report_of_the_baseline_alone_sends_its_dynamic() -> None:
    body = household_report_input(baseline={"dynamic_id": str(DYNAMIC_ID)}, reform=None)

    request = household_report_request(body)

    assert request["baseline"] == {"policy_id": None, "dynamic_id": str(DYNAMIC_ID)}
    assert request["reform"] is None


def test_a_dynamic_the_service_cannot_find_is_the_callers_error() -> None:
    service = RecordingService(
        status_code=400,
        body={
            "code": "unknown_dynamic",
            "detail": "uk has no stored dynamic the request's reform names.",
        },
    )

    # The route answers SimulationServiceInvalidRequestError with 422.
    with pytest.raises(SimulationServiceInvalidRequestError) as refused:
        service.client().submit_household_report(
            household_report_input(reform={"dynamic_id": str(DYNAMIC_ID)})
        )

    assert str(refused.value) == (
        "The simulation service cannot run this request (unknown_dynamic): "
        "uk has no stored dynamic the request's reform names."
    )


def test_a_sides_dynamic_the_service_cannot_calculate_is_refused_at_its_field() -> None:
    service = RecordingService(
        status_code=422,
        body={
            "code": "missing_parameters",
            "detail": [
                {
                    "loc": ["body", "reform", "dynamic_id", ASSUMED_PARAMETER],
                    "msg": "the catalog version for .py 6.10.0 has no such parameter",
                    "type": "missing_parameter",
                }
            ],
        },
    )

    with pytest.raises(SimulationServiceInvalidRequestError) as refused:
        service.client().submit_household_report(
            household_report_input(reform={"dynamic_id": str(DYNAMIC_ID)})
        )

    assert str(refused.value) == (
        "The simulation service cannot run this request (missing_parameters): "
        f"reform.dynamic_id.{ASSUMED_PARAMETER}: the catalog version for .py "
        "6.10.0 has no such parameter"
    )


def test_a_household_report_the_service_refuses_is_reported_with_its_reason() -> None:
    service = RecordingService(
        status_code=422,
        body={
            "code": "household_not_calculable",
            "detail": "The household has no default year",
        },
    )

    with pytest.raises(SimulationServiceInvalidRequestError) as refused:
        service.client().submit_household_report(household_report_input())

    assert str(refused.value) == (
        "The simulation service cannot run this request (household_not_calculable): "
        "The household has no default year"
    )


@pytest.mark.parametrize(
    "code",
    [
        "unknown_household",
        "no_household_function",
        "unknown_policy",
        "unknown_policyengine_version",
        "country_package_version_mismatch",
    ],
)
def test_a_household_400_that_is_not_the_callers_error_is_unavailable(
    code: str,
) -> None:
    # The Public API checks the household and policies before sending. The
    # service's workers, and their household functions, are its own state.
    service = RecordingService(
        status_code=400, body={"code": code, "detail": "No such row."}
    )

    # The route answers SimulationServiceUnavailableError with 503.
    with pytest.raises(SimulationServiceUnavailableError) as unavailable:
        service.client().submit_household_report(household_report_input())

    assert str(unavailable.value) == (
        f"The simulation service refused the report ({code}): No such row."
    )
    assert unavailable.value.created_record_id is None


def test_a_household_report_the_unavailable_service_created_is_named() -> None:
    service = RecordingService(
        status_code=503,
        body={
            "code": "modal_call_refused",
            "detail": "Modal refused the call, and the run was failed.",
            "report_id": str(REPORT_ID),
        },
    )

    with pytest.raises(SimulationServiceUnavailableError) as unavailable:
        service.client().submit_household_report(household_report_input())

    assert unavailable.value.created_record_id == REPORT_ID
    assert str(unavailable.value) == (
        f"The simulation service created report {REPORT_ID}, but is "
        "unavailable (503 modal_call_refused)."
    )


def test_a_household_report_the_service_failed_may_have_been_created() -> None:
    service = RecordingService(
        status_code=500, body={"code": "internal_error", "detail": "boom"}
    )

    with pytest.raises(SimulationServiceInternalError, match="500 internal_error"):
        service.client().submit_household_report(household_report_input())


def test_an_answer_with_fields_the_public_api_does_not_read_is_accepted() -> None:
    service = RecordingService(
        body={**REPORT_CREATED, "baseline_simulation_id": str(HOUSEHOLD_ID)}
    )

    submitted = service.client().submit_household_report(household_report_input())

    assert submitted.report_id == REPORT_ID

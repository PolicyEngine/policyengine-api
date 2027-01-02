"""Find or create the migration's reports through the simulation service, with no run.

The one-time saved-record migration (D4 · 1) sends each region report's API v2
definition to the simulation service's ``POST /reports/without-run`` (D4 · 0)
and keeps the report ID it answers.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from uuid import UUID

import httpx
import pytest
from policyengine_api_simulation_client.api.default import create_report_without_run
from policyengine_api_simulation_client.models import (
    BudgetWindowReportRequest,
    EconomyReportRequest,
    HouseholdReportRequest,
)

from policyengine_api.libs.simulation_reports_without_runs import (
    REPORTS_WITHOUT_RUN_PATH,
    SimulationServiceReportSubmitter,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportDefinition,
    ApiV2ReportKind,
    PolicySide,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
    ReportSubmissionUnavailableError,
)
from policyengine_api.services.v2.simulation_service.types import (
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
REPORT_ID = UUID("00000000-0000-0000-0000-00000000d421")
POLICY_ID = UUID("00000000-0000-0000-0000-00000000d422")
DYNAMIC_ID = UUID("00000000-0000-0000-0000-00000000d423")
HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000d424")
BASELINE_SIMULATION_ID = "00000000-0000-0000-0000-00000000d425"
REFORM_SIMULATION_ID = "00000000-0000-0000-0000-00000000d426"
# What the simulation service answers once it has found or created a report.
REPORT_FOUND_OR_CREATED = {
    "report_id": str(REPORT_ID),
    "report_type": "economy",
    "baseline_simulation_id": BASELINE_SIMULATION_ID,
    "reform_simulation_id": REFORM_SIMULATION_ID,
}
CURRENT_LAW = PolicySide(policy_id=None, dynamic_id=None)
REFORM = PolicySide(policy_id=POLICY_ID, dynamic_id=DYNAMIC_ID)
ECONOMY_REPORT = ApiV2ReportDefinition(
    country_id="us",
    kind=ApiV2ReportKind.ECONOMY,
    baseline=CURRENT_LAW,
    reform=REFORM,
    year=2025,
    region_code="state/ca",
    budget_window_size=None,
    household_id=None,
)
BUDGET_WINDOW = dataclasses.replace(
    ECONOMY_REPORT,
    kind=ApiV2ReportKind.BUDGET_WINDOW,
    region_code="us",
    budget_window_size=10,
)
HOUSEHOLD_REPORT = ApiV2ReportDefinition(
    country_id="uk",
    kind=ApiV2ReportKind.HOUSEHOLD,
    baseline=CURRENT_LAW,
    reform=None,
    year=None,
    region_code=None,
    budget_window_size=None,
    household_id=HOUSEHOLD_ID,
)


@pytest.fixture(autouse=True)
def configured_simulation_service(monkeypatch):
    """Name the Cloud Run simulation service; set no gateway credentials."""
    for name in ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMULATION_ENTRYPOINT_URL", f"{SIMULATION_URL}/")
    monkeypatch.setenv("SIM_ENTRYPOINT", "old_gateway_direct")
    monkeypatch.setenv("OLD_SIMULATION_GATEWAY_URL", "https://old.example.test")


class ScriptedService:
    """The simulation service, answering every request with one scripted answer."""

    def __init__(
        self, status_code: int = 201, body: object = REPORT_FOUND_OR_CREATED
    ) -> None:
        self.status_code = status_code
        self.body = body
        self.requests: list[httpx.Request] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.body, bytes):
            return httpx.Response(self.status_code, content=self.body)
        return httpx.Response(self.status_code, json=self.body)

    def submit(self, definition: ApiV2ReportDefinition) -> UUID:
        submitter = SimulationServiceReportSubmitter.from_environment(
            transport=httpx.MockTransport(self.answer)
        )
        return submitter.find_or_create_report(definition)

    def sent_body(self) -> dict[str, Any]:
        (request,) = self.requests
        return json.loads(request.content)


def _submitter_raising(
    error_type: type[httpx.TransportError],
) -> SimulationServiceReportSubmitter:
    def fail(request: httpx.Request) -> httpx.Response:
        msg = "the transport failed"
        raise error_type(msg, request=request)

    return SimulationServiceReportSubmitter.from_environment(
        transport=httpx.MockTransport(fail)
    )


def test_an_economy_report_is_found_or_created_by_its_definition_without_a_run() -> (
    None
):
    service = ScriptedService()

    report_id = service.submit(ECONOMY_REPORT)

    assert report_id == REPORT_ID
    (request,) = service.requests
    assert request.method == "POST"
    assert str(request.url) == f"{SIMULATION_URL}/reports/without-run"
    assert REPORTS_WITHOUT_RUN_PATH == "/reports/without-run"
    assert service.sent_body() == {
        "country": "us",
        "report_type": "economy",
        "year": 2025,
        "region_code": "state/ca",
        "baseline": {"policy_id": None, "dynamic_id": None},
        "reform": {"policy_id": str(POLICY_ID), "dynamic_id": str(DYNAMIC_ID)},
        "include_cliffs": False,
        **installed_versions("us"),
    }


def test_a_budget_window_sends_its_size_and_no_cliff_impacts() -> None:
    service = ScriptedService()

    service.submit(BUDGET_WINDOW)

    assert service.sent_body() == {
        "country": "us",
        "report_type": "budget_window",
        "year": 2025,
        "region_code": "us",
        "baseline": {"policy_id": None, "dynamic_id": None},
        "reform": {"policy_id": str(POLICY_ID), "dynamic_id": str(DYNAMIC_ID)},
        "budget_window_size": 10,
        **installed_versions("us"),
    }


def test_a_household_report_of_the_baseline_alone_names_its_household() -> None:
    service = ScriptedService()

    service.submit(HOUSEHOLD_REPORT)

    assert service.sent_body() == {
        "country": "uk",
        "report_type": "household",
        "household_id": str(HOUSEHOLD_ID),
        "baseline": {"policy_id": None},
        "reform": None,
        **installed_versions("uk"),
    }


def test_a_household_side_names_its_dynamic_only_when_it_has_one() -> None:
    service = ScriptedService()

    service.submit(
        dataclasses.replace(
            HOUSEHOLD_REPORT,
            baseline=PolicySide(policy_id=None, dynamic_id=DYNAMIC_ID),
            reform=PolicySide(policy_id=POLICY_ID, dynamic_id=None),
        )
    )

    body = service.sent_body()
    assert body["baseline"] == {"policy_id": None, "dynamic_id": str(DYNAMIC_ID)}
    assert body["reform"] == {"policy_id": str(POLICY_ID)}


@pytest.mark.parametrize(
    ("definition", "generated_model"),
    [
        (ECONOMY_REPORT, EconomyReportRequest),
        (BUDGET_WINDOW, BudgetWindowReportRequest),
        (HOUSEHOLD_REPORT, HouseholdReportRequest),
    ],
)
def test_each_report_is_the_request_the_generated_operation_builds(
    definition: ApiV2ReportDefinition,
    generated_model: type[
        EconomyReportRequest | BudgetWindowReportRequest | HouseholdReportRequest
    ],
) -> None:
    service = ScriptedService()

    service.submit(definition)

    (request,) = service.requests
    generated = create_report_without_run._get_kwargs(
        body=generated_model.from_dict(service.sent_body())
    )
    assert (request.method, request.url.path) == (
        generated["method"].upper(),
        generated["url"],
    )
    assert service.sent_body() == generated["json"]
    assert request.headers["content-type"] == generated["headers"]["Content-Type"]


@pytest.mark.parametrize("status_code", [201, 202])
def test_a_report_found_or_created_is_read_from_either_created_status(
    status_code: int,
) -> None:
    assert ScriptedService(status_code).submit(ECONOMY_REPORT) == REPORT_ID


@pytest.mark.parametrize("definition", [ECONOMY_REPORT, BUDGET_WINDOW])
def test_an_economy_report_or_budget_window_without_a_reform_is_not_sent(
    definition: ApiV2ReportDefinition,
) -> None:
    service = ScriptedService()

    with pytest.raises(ValueError, match=f"the {definition.kind.value} report has no"):
        service.submit(dataclasses.replace(definition, reform=None))

    assert service.requests == []


def test_a_definition_the_report_inputs_refuse_is_refused_unsent() -> None:
    service = ScriptedService()

    with pytest.raises(ReportSubmissionRefusedError) as refused:
        service.submit(dataclasses.replace(ECONOMY_REPORT, year=1800))

    assert refused.value.code == "invalid_report_definition"
    assert "year" in str(refused.value)
    assert service.requests == []


def test_a_refusal_of_the_whole_definition_names_the_definition() -> None:
    service = ScriptedService()

    with pytest.raises(ReportSubmissionRefusedError) as refused:
        service.submit(dataclasses.replace(BUDGET_WINDOW, year=2195))

    assert refused.value.code == "invalid_report_definition"
    assert str(refused.value) == (
        "the report's definition isn't valid: definition: Value error, a budget "
        "window must end in 2200 or earlier"
    )
    assert service.requests == []


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"report_id": "not-a-uuid"},
        {"report_type": "economy"},
    ],
)
def test_a_created_answer_that_cannot_be_read_can_be_sent_again(body: object) -> None:
    with pytest.raises(ReportSubmissionUnavailableError) as unavailable:
        ScriptedService(201, body).submit(ECONOMY_REPORT)

    assert str(unavailable.value) == (
        "its answer naming the report can't be read (201); running the command "
        "again finds the report by its definition"
    )


def test_a_refusal_names_the_services_code_and_reason() -> None:
    service = ScriptedService(
        400,
        {"detail": "Region state/zz is not in the catalog", "code": "unknown_region"},
    )

    with pytest.raises(ReportSubmissionRefusedError) as refused:
        service.submit(ECONOMY_REPORT)

    assert refused.value.code == "unknown_region"
    assert str(refused.value) == "Region state/zz is not in the catalog"


def test_a_refusal_of_request_fields_names_each_field_and_its_status() -> None:
    service = ScriptedService(
        422,
        {
            "detail": [
                {"loc": ["body", "year"], "msg": "Input should be at most 2200"},
                {"loc": ["body", "region_code"], "msg": "Field required"},
            ]
        },
    )

    with pytest.raises(ReportSubmissionRefusedError) as refused:
        service.submit(ECONOMY_REPORT)

    assert refused.value.code == "422"
    assert str(refused.value) == (
        "year: Input should be at most 2200; region_code: Field required"
    )


@pytest.mark.parametrize(
    "body",
    [
        b"<html>Bad request</html>",
        {"detail": "Bad request", "code": "Traceback (most recent call last)"},
    ],
)
def test_a_refusal_names_only_a_code_that_is_a_fixed_identifier(body: object) -> None:
    with pytest.raises(ReportSubmissionRefusedError) as refused:
        ScriptedService(400, body).submit(ECONOMY_REPORT)

    assert refused.value.code == "400"
    assert "Traceback" not in str(refused.value)


def test_a_refusal_whose_reason_cannot_be_read_says_so() -> None:
    with pytest.raises(ReportSubmissionRefusedError) as refused:
        ScriptedService(422, b"not json").submit(ECONOMY_REPORT)

    assert str(refused.value) == "the simulation service gave no readable reason"


@pytest.mark.parametrize(
    ("status_code", "body", "status_text"),
    [
        (
            503,
            {
                "detail": "manifest at gs://bucket/secret",
                "code": "manifest_unavailable",
            },
            "503 manifest_unavailable",
        ),
        (503, b"Service Unavailable", "503"),
        (
            500,
            {"detail": "KeyError: 'x'", "code": "internal_error"},
            "500 internal_error",
        ),
        (502, b"Bad Gateway", "502"),
        (504, b"Gateway Timeout", "504"),
        (403, b"Forbidden", "403"),
        (404, {"detail": "Not Found"}, "404"),
        (429, b"Too Many Requests", "429"),
    ],
)
def test_any_other_answer_can_be_sent_again_and_names_no_reason(
    status_code: int, body: object, status_text: str
) -> None:
    with pytest.raises(ReportSubmissionUnavailableError) as unavailable:
        ScriptedService(status_code, body).submit(ECONOMY_REPORT)

    assert str(unavailable.value) == (
        f"it answered {status_text}; running the command again finds or creates "
        "the report by its definition"
    )


@pytest.mark.parametrize(
    "code",
    [
        "unknown_policyengine_version",
        "country_package_version_mismatch",
        "unknown_catalog_version",
        "no_economy_worker",
        "no_household_function",
        "dataset_not_in_bundle",
    ],
)
def test_a_refusal_of_api_v1s_version_is_not_the_reports(code: str) -> None:
    """The service refuses the versions API v1 names, whatever the report."""
    service = ScriptedService(400, {"detail": "It has no 9.8.7.", "code": code})

    with pytest.raises(ReportSubmissionUnavailableError) as unavailable:
        service.submit(ECONOMY_REPORT)

    assert str(unavailable.value) == (
        "it can't calculate on the version API v1 is deployed with "
        f"(400 {code}: It has no 9.8.7.); running the command again once it can "
        "finds or creates the report by its definition"
    )


@pytest.mark.parametrize(
    "error_type", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
)
def test_a_connection_never_made_can_be_sent_again(
    error_type: type[httpx.TransportError],
) -> None:
    with pytest.raises(ReportSubmissionUnavailableError, match="could not be reached"):
        _submitter_raising(error_type).find_or_create_report(ECONOMY_REPORT)


@pytest.mark.parametrize(
    "error_type", [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError]
)
def test_an_answer_lost_after_sending_can_be_sent_again(
    error_type: type[httpx.TransportError],
) -> None:
    with pytest.raises(ReportSubmissionUnavailableError) as lost:
        _submitter_raising(error_type).find_or_create_report(ECONOMY_REPORT)

    assert str(lost.value) == (
        "The simulation service may have received the request, but its answer "
        f"was lost ({error_type.__name__}). Running the command again finds the "
        "report it created by its definition."
    )


def test_without_the_simulation_service_configured_no_submitter_is_built(
    monkeypatch,
) -> None:
    monkeypatch.delenv("SIMULATION_ENTRYPOINT_URL")

    with pytest.raises(SimulationServiceUnavailableError, match="not configured"):
        SimulationServiceReportSubmitter.from_environment()


def test_closing_the_submitter_closes_its_http_client() -> None:
    submitter = SimulationServiceReportSubmitter.from_environment(
        transport=httpx.MockTransport(ScriptedService().answer)
    )

    submitter.close()

    with pytest.raises(RuntimeError, match="closed"):
        submitter.find_or_create_report(ECONOMY_REPORT)

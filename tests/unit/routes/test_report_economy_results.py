"""An economy report is completed with the API's own calculation, not the one sent.

The economy and report routes run here on one in-memory cache and one fake
simulation service, so a report finds a result only if its request names the
same stored calculation as the website's.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy import select

from policyengine_api.data.v1_models import ReportOutput, ReportOutputRun
from policyengine_api.libs.simulation_entrypoint_transport import (
    SimulationEntrypointConnectionError,
)
from policyengine_api.routes import economy_routes, report_output_routes
from policyengine_api.runtime_cache.core import CacheNamespace
from policyengine_api.runtime_cache.fake import InMemoryCacheBackend
from policyengine_api.runtime_cache.reform_impacts import ReformImpactCache
from policyengine_api.services import economy_service as economy_service_module
from policyengine_api.services.economic_impact_request import EconomicImpactRequest
from policyengine_api.services.economy_service import EconomyService
from policyengine_api.services.reform_impacts_service import ReformImpactsService
from policyengine_api.services.report_output_service import ReportOutputService
from policyengine_api.services.simulation_service import SimulationService
from policyengine_api.spm import SPMValidationError
from policyengine_api.utils.get_current_law import get_current_law_policy_id
from tests.fixtures.services.economy_service import ECONOMY_SERVICE_LOGGER_MODULES
from tests.fixtures.services.report_output_fixtures import insert_outdated_report_output
from tests.fixtures.spm import worker_result_fields, worker_spm_capability

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from sqlalchemy.orm import Session, sessionmaker
    from werkzeug.test import TestResponse

YEAR = "2026"
BASELINE, REFORM = 2, 1
SENT = {"budgetary_impact": "sent by the client"}
NOT_READY = "no finished calculation for this report"
# Each region as a simulation stores it, and as the website requests it.
REGIONS = [
    pytest.param("us", "us", "us", id="us"),
    pytest.param("us", "state/ca", "state/ca", id="us-state"),
    pytest.param("us", "ca", "ca", id="us-state-without-its-type"),
    pytest.param(
        "us", "congressional_district/CA-37", "congressional_district/CA-37", id="us-cd"
    ),
    pytest.param("us", "place/NJ-57000", "place/NJ-57000", id="us-place"),
    pytest.param("uk", "uk", "uk", id="uk"),
    pytest.param("uk", "country/wales", "country/wales", id="uk-country"),
    pytest.param(
        "uk", "country/ni", "country/northern_ireland", id="uk-country-replaced-code"
    ),
    pytest.param("uk", "ni", "country/northern_ireland", id="uk-replaced-bare-code"),
]


def own_result(country_id: str) -> dict[str, Any]:
    fields = worker_result_fields(years=[YEAR]) if country_id == "us" else {}
    return {"budget": {"budgetary_impact": 42}, **fields}


@dataclass
class Harness:
    client: FlaskClient
    sessions: sessionmaker[Session]
    gateway: Mock
    backend: InMemoryCacheBackend

    def simulation(self, country_id: str, region: str, policy_id: int) -> int:
        return (
            SimulationService(self.sessions)
            .get_or_create_simulation(country_id, region, "geography", policy_id)
            .simulation.id
        )

    def report(
        self, country_id: str = "uk", region: str = "uk", *, policies: tuple = ()
    ) -> int:
        simulation_ids = [
            self.simulation(country_id, region, policy_id)
            for policy_id in policies or (BASELINE, REFORM)
        ]
        response = self.client.post(
            f"/{country_id}/report",
            json={
                "simulation_1_id": simulation_ids[0],
                "simulation_2_id": (simulation_ids[1:] or [None])[0],
                "year": YEAR,
            },
        )
        return response.json["result"]["id"]

    def calculate(
        self,
        country_id: str = "uk",
        region: str = "uk",
        *,
        reform: int = REFORM,
        baseline: int = BASELINE,
        **query: str,
    ) -> dict[str, Any] | None:
        """Request the calculation as the website does, until it is finished."""
        self.gateway.get_execution_result.return_value = own_result(country_id)
        for _poll in range(2):
            body: dict[str, Any] = self.client.get(
                f"/{country_id}/economy/{reform}/over/{baseline}",
                query_string={"region": region, "time_period": YEAR, **query},
            ).json
        assert body["status"] == "ok", body
        return body["result"]

    def complete(self, country_id: str, report_id: int) -> TestResponse:
        return self.client.patch(
            f"/{country_id}/report",
            json={"id": report_id, "status": "complete", "output": SENT},
        )

    def stored(self, report_id: int) -> tuple[str, Any, list[Any]]:
        """Return the report's status and output, and its runs' outputs."""
        with self.sessions() as session:
            report = session.get_one(ReportOutput, report_id)
            outputs = session.scalars(
                select(ReportOutputRun.output).where(
                    ReportOutputRun.report_output_id == report_id
                )
            ).all()
            return report.status, report.output, list(outputs)


@pytest.fixture
def harness(
    orm_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> Harness:
    gateway = Mock()
    gateway.get_spm_capability.return_value = worker_spm_capability()
    gateway.resolve_app_name.side_effect = lambda _country, version=None, **_: (
        "test-worker",
        version,
    )
    gateway.run.return_value = SimpleNamespace()
    gateway.get_execution_id.return_value = "job"
    gateway.get_execution_by_id.return_value = SimpleNamespace(
        resolved_app_name="test-worker"
    )
    gateway.get_execution_status.return_value = "complete"
    policies = Mock()
    policies.get_policy_json.return_value = {}
    backend = InMemoryCacheBackend()
    economy = EconomyService(
        policy_service_=policies,
        reform_impacts_service_=ReformImpactsService(
            ReformImpactCache(backend, CacheNamespace("test", "report-results"))
        ),
        simulation_entrypoint_=gateway,
    )
    monkeypatch.setattr(economy_routes, "economy_service", economy)
    monkeypatch.setattr(
        report_output_routes,
        "report_output_service",
        ReportOutputService(orm_session_factory, economy),
    )
    for module_name in ECONOMY_SERVICE_LOGGER_MODULES:
        monkeypatch.setattr(f"{module_name}.logger", Mock())
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(economy_routes.economy_bp)
    app.register_blueprint(report_output_routes.report_output_bp)
    return Harness(app.test_client(), orm_session_factory, gateway, backend)


@pytest.mark.parametrize(("country_id", "region", "requested_region"), REGIONS)
def test_a_report_is_completed_with_the_result_the_economy_route_answers(
    harness: Harness, country_id: str, region: str, requested_region: str
) -> None:
    report_id = harness.report(country_id, region)
    result = harness.calculate(country_id, requested_region)
    harness.gateway.reset_mock()

    completed = harness.complete(country_id, report_id)

    assert completed.status_code == 200, completed.json
    assert completed.json["message"] == "Report output updated successfully"
    assert json.loads(completed.json["result"]["output"]) == result
    assert harness.stored(report_id) == ("complete", result, [result])
    harness.gateway.run.assert_not_called()
    harness.gateway.get_execution_by_id.assert_not_called()


def test_a_report_on_one_policy_is_completed_with_that_policys_result(
    harness: Harness,
) -> None:
    report_id = harness.report(policies=(BASELINE,))
    result = harness.calculate(reform=BASELINE)

    assert harness.complete("uk", report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


def test_a_report_with_no_calculation_stays_as_it_was(harness: Harness) -> None:
    report_id = harness.report()

    refused = harness.complete("uk", report_id)

    assert refused.status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])
    harness.gateway.run.assert_not_called()
    result = harness.calculate()
    assert harness.complete("uk", report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


@pytest.mark.parametrize("state", ["submitted", "failed"])
def test_an_unfinished_or_failed_calculation_completes_no_report(
    harness: Harness, state: str
) -> None:
    report_id = harness.report()
    harness.gateway.get_execution_status.return_value = state
    harness.gateway.get_execution_by_id.return_value = SimpleNamespace(
        error="Failed", run_progress=None
    )
    for _poll in range(2):
        harness.client.get(
            f"/uk/economy/{REFORM}/over/{BASELINE}",
            query_string={"region": "uk", "time_period": YEAR},
        )

    assert harness.complete("uk", report_id).status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])


@pytest.mark.parametrize(
    "other",
    [{"region": "country/wales"}, {"reform": 3}, {"time_period": "2027"}],
    ids=["region", "policy", "year"],
)
def test_another_calculation_completes_no_report(
    harness: Harness, other: dict[str, Any]
) -> None:
    report_id = harness.report()
    harness.calculate(**other)

    assert harness.complete("uk", report_id).status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])


@pytest.mark.parametrize(
    ("country_id", "stored_region", "requested_region"),
    [
        ("us", "state/CA", "state/ca"),
        ("us", "US", "us"),
        ("us", "congressional_district/ca-37", "congressional_district/CA-37"),
        ("uk", "country/Wales", "country/wales"),
    ],
)
def test_a_region_stored_in_another_case_still_finds_its_result(
    harness: Harness, country_id: str, stored_region: str, requested_region: str
) -> None:
    report_id = harness.report(country_id, stored_region)
    result = harness.calculate(country_id, requested_region)

    assert harness.complete(country_id, report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


def test_simulations_whose_regions_differ_only_in_case_are_on_one_place(
    harness: Harness,
) -> None:
    created = harness.client.post(
        "/us/report",
        json={
            "simulation_1_id": harness.simulation("us", "state/CA", BASELINE),
            "simulation_2_id": harness.simulation("us", "state/ca", REFORM),
            "year": YEAR,
        },
    )
    report_id = created.json["result"]["id"]
    result = harness.calculate("us", "state/ca")

    assert harness.complete("us", report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


def test_a_policy_id_of_0_is_current_law(harness: Harness) -> None:
    current_law = get_current_law_policy_id("uk")
    report_id = harness.report(policies=(0,))
    result = harness.calculate(reform=0, baseline=current_law)

    assert harness.complete("uk", report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


def test_completing_a_report_clears_its_error_message(harness: Harness) -> None:
    report_id = harness.report()
    harness.client.patch(
        "/uk/report", json={"id": report_id, "status": "error", "error_message": "Old"}
    )
    harness.calculate()

    completed = harness.client.patch(
        "/uk/report",
        json={
            "id": report_id,
            "status": "complete",
            "output": SENT,
            "error_message": "Sent",
        },
    )

    assert completed.status_code == 200
    assert completed.json["result"]["error_message"] is None


def test_a_result_that_expired_completes_no_report(harness: Harness) -> None:
    report_id = harness.report()
    harness.calculate()
    harness.backend.advance(31 * 24 * 60 * 60)

    assert harness.complete("uk", report_id).status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])


def test_a_result_from_a_replaced_worker_completes_no_report(harness: Harness) -> None:
    report_id = harness.report()
    harness.calculate()
    harness.gateway.resolve_app_name.side_effect = lambda _country, version=None, **_: (
        "next-worker",
        version,
    )

    assert harness.complete("uk", report_id).status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])


def test_a_result_that_fails_certification_completes_no_report(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id = harness.report("us", "us")
    harness.calculate("us", "us")

    def refuse(*_: object, **__: object) -> None:
        code = "SPM_CONFIGURATION_UNAVAILABLE"
        raise SPMValidationError(code, "not certified")

    monkeypatch.setattr(economy_service_module, "validate_worker_result", refuse)

    assert harness.complete("us", report_id).status_code == 409
    assert harness.stored(report_id) == ("pending", None, [None])


def test_the_calculation_is_looked_up_before_the_report_is_locked(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id = harness.report()
    harness.calculate()
    service = report_output_routes.report_output_service
    steps: list[str] = []
    find = service._finished_impacts.find_finished_economic_impact
    select_report = service._select_report_output

    def recorded_find(*arguments: Any) -> dict[str, Any] | None:
        steps.append("lookup")
        return find(*arguments)

    def recorded_select(*arguments: Any, **options: Any) -> ReportOutput | None:
        if options.get("for_update"):
            steps.append("lock")
        return select_report(*arguments, **options)

    monkeypatch.setattr(
        service._finished_impacts, "find_finished_economic_impact", recorded_find
    )
    monkeypatch.setattr(service, "_select_report_output", recorded_select)

    assert harness.complete("uk", report_id).status_code == 200
    assert steps[0] == "lookup"
    assert steps.count("lookup") == 1
    assert "lock" in steps


def test_a_year_without_calculations_gives_400(harness: Harness) -> None:
    created = harness.client.post(
        "/uk/report",
        json={
            "simulation_1_id": harness.simulation("uk", "uk", BASELINE),
            "year": "1999",
        },
    )
    report_id = created.json["result"]["id"]

    assert harness.complete("uk", report_id).status_code == 400
    assert harness.stored(report_id) == ("pending", None, [None])


def test_a_report_on_two_places_is_not_completed(harness: Harness) -> None:
    created = harness.client.post(
        "/uk/report",
        json={
            "simulation_1_id": harness.simulation("uk", "uk", BASELINE),
            "simulation_2_id": harness.simulation("uk", "country/wales", REFORM),
            "year": YEAR,
        },
    )
    report_id = created.json["result"]["id"]
    harness.calculate()

    assert harness.complete("uk", report_id).status_code == 400
    assert harness.stored(report_id) == ("pending", None, [None])


def test_a_calculation_the_api_cannot_read_leaves_the_report_to_try_again(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id = harness.report()
    result = harness.calculate()

    def unreachable(*_: object, **__: object) -> None:
        msg = "cache down"
        raise ConnectionError(msg)

    with monkeypatch.context() as outage:
        outage.setattr(harness.backend, "zrevrange", unreachable)
        assert harness.complete("uk", report_id).status_code == 503
    assert harness.stored(report_id) == ("pending", None, [None])
    assert harness.complete("uk", report_id).status_code == 200
    assert harness.stored(report_id) == ("complete", result, [result])


@pytest.mark.parametrize(
    "error",
    [
        SimulationEntrypointConnectionError("GET", "/versions"),
        SPMValidationError("SPM_CONFIGURATION_UNAVAILABLE", "error status"),
    ],
    ids=["no-response", "error-status"],
)
def test_a_simulation_service_that_cannot_be_checked_gives_503(
    harness: Harness, error: Exception
) -> None:
    report_id = harness.report("us", "us")
    harness.gateway.get_spm_capability.side_effect = error

    assert harness.complete("us", report_id).status_code == 503
    assert harness.stored(report_id) == ("pending", None, [None])


@pytest.mark.parametrize("status", ["pending", "error"])
def test_an_update_that_does_not_complete_a_report_stores_no_output(
    harness: Harness, status: str
) -> None:
    report_id = harness.report()

    response = harness.client.patch(
        "/uk/report", json={"id": report_id, "status": status, "output": SENT}
    )

    assert response.status_code == 200
    assert harness.stored(report_id) == (status, None, [None])


def test_an_update_with_only_an_output_is_refused(harness: Harness) -> None:
    report_id = harness.report()

    response = harness.client.patch(
        "/uk/report", json={"id": report_id, "output": SENT}
    )

    assert response.status_code == 400
    assert harness.stored(report_id) == ("pending", None, [None])


def test_a_complete_report_answers_without_looking_for_a_calculation(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    report_id = harness.report()
    result = harness.calculate()
    harness.complete("uk", report_id)
    monkeypatch.setattr(
        economy_routes.economy_service,
        "find_finished_economic_impact",
        Mock(side_effect=AssertionError("looked for a calculation")),
    )

    again = harness.complete("uk", report_id)

    assert again.status_code == 200
    assert again.json["message"] == "Report output already complete; nothing changed"
    assert harness.stored(report_id) == ("complete", result, [result])


def test_an_outdated_id_completes_the_current_report(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    outdated_id = insert_outdated_report_output(
        harness.sessions,
        monkeypatch,
        country_id="uk",
        simulation_1_id=harness.simulation("uk", "uk", BASELINE),
        simulation_2_id=harness.simulation("uk", "uk", REFORM),
        year=YEAR,
        output={"outdated": True},
    )
    result = harness.calculate()

    completed = harness.complete("uk", outdated_id)

    assert completed.status_code == 200
    assert completed.json["result"]["id"] == outdated_id
    assert json.loads(completed.json["result"]["output"]) == result
    assert harness.stored(harness.report()) == ("complete", result, [result])


def test_a_country_without_economy_years_has_no_finished_calculation(
    harness: Harness,
) -> None:
    request = EconomicImpactRequest(
        country_id="ca",
        policy_id=REFORM,
        baseline_policy_id=BASELINE,
        region="ca",
        dataset="default",
        options={},
        api_version=None,
    )

    found = economy_routes.economy_service.find_finished_economic_impact(request, YEAR)

    assert found is None
    harness.gateway.get_spm_capability.assert_not_called()


def test_the_report_routes_use_the_economy_service() -> None:
    service = report_output_routes.report_output_service

    assert type(service._finished_impacts) is EconomyService

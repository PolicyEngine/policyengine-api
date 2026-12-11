"""A complete, verified simulation or report result is final.

``PATCH /{country_id}/simulation`` and ``PATCH /{country_id}/report`` take no
credential: the browser that ran a calculation stores its result, and records
are shared, since identical requests reuse one record. So once a record holds
a complete result, an update may only repeat it (a retried write, or a second
browser finishing the same calculation) and never change it. Changing it
answers 409 and leaves the record and its runs as they were.

These are not final:

- a record without output or without server evidence for that output;
- a simulation's stale SPM output, which the server resets and runs again;
- a simulation result from an older country model, which a browser that runs
  the calculation again replaces with the installed model's;
- a report while a rerun the server started is pending or running;
- a completed US economy output that fails current validation, which a valid
  completion can replace.

An update to a report stored under an outdated cache version goes to its
current equivalent, the record reads serve for that ID, and the rule applies
there.
"""

import json
import uuid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import Flask
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from sqlalchemy import inspect, select

from policyengine_api import constants
from policyengine_api.constants import (
    COUNTRY_PACKAGE_VERSIONS,
    get_report_output_cache_version,
)
from policyengine_api.data.v1_models import (
    Household,
    Policy,
    ReportOutput,
    ReportOutputRun,
    Simulation,
    SimulationRun,
)
from policyengine_api.routes.error_routes import error_bp
from policyengine_api.routes.report_output_routes import report_output_bp
from policyengine_api.routes.simulation_routes import simulation_bp
from policyengine_api.runtime_cache.core import CacheNamespace
from policyengine_api.runtime_cache.fake import InMemoryCacheBackend
from policyengine_api.runtime_cache.household_calculations import (
    HouseholdCalculationCache,
)
from policyengine_api.services.household_calculation_service import (
    CalculationResult,
    HouseholdCalculationService,
)
from policyengine_api.services.report_output_service import ReportOutputService
from policyengine_api.services.report_run_service import (
    NewReportOutputRun,
    ReportRunService,
)
from policyengine_api.services.simulation_service import SimulationService
from tests.fixtures.result_verification import result_evidence, verify_stored_result
from tests.fixtures.spm import household_result_fields

SPM_RECEIPT = {
    "schema_version": "canonical-spm-provenance-v2",
    "forecast_id": "canonical-forecast",
    "forecast_sha256": "a" * 64,
    "scenario": "ce_trend",
    "geography_kind": "national",
    "geography_id": None,
    "county_vintage": "2020",
    "as_of": None,
    "years": ["2025"],
    "runtime_versions": {
        "policyengine": "6.2.1",
        "policyengine-core": "3.32.10",
        "policyengine-us": "2.2.1",
        "spm-calculator": "1.0.0",
    },
}
HOUSEHOLD_RESULT = {"household": {"people": {"you": {"net_income": {"2026": 1}}}}}
FORGED_RESULT = {"household": {"people": {"you": {"net_income": {"2026": 999}}}}}


def economy_output(budgetary_impact: int) -> dict:
    return {
        "spm_provenance": {
            "schema_version": "canonical-spm-comparison-v2",
            "baseline": {"receipt": SPM_RECEIPT, "execution_count": 2},
            "reform": {"receipt": SPM_RECEIPT, "execution_count": 2},
        },
        "budgetary_impact": budgetary_impact,
    }


@pytest.fixture
def calculation_backend():
    return InMemoryCacheBackend()


@pytest.fixture
def calculation_cache(calculation_backend):
    return HouseholdCalculationCache(calculation_backend, CacheNamespace("test", "api"))


@pytest.fixture
def client(orm_session_factory, calculation_cache):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(error_bp)
    app.register_blueprint(simulation_bp)
    app.register_blueprint(report_output_bp)
    with (
        patch(
            "policyengine_api.routes.simulation_routes.simulation_service",
            SimulationService(orm_session_factory, calculation_cache.verification),
        ),
        patch(
            "policyengine_api.routes.report_output_routes.report_output_service",
            ReportOutputService(orm_session_factory),
        ),
    ):
        yield app.test_client()


def _new_simulation(client, *, population_type="household", population_id=None):
    response = client.post(
        "/us/simulation",
        json={
            "population_id": population_id or f"household-{uuid.uuid4()}",
            "population_type": population_type,
            "policy_id": 1,
        },
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["result"]["id"]


def _new_report(client):
    simulation_id = _new_simulation(client)
    response = client.post("/us/report", json={"simulation_1_id": simulation_id})
    assert response.status_code == 201, response.get_json()
    return response.get_json()["result"]["id"]


def _new_economy_report(client):
    baseline = _new_simulation(client, population_type="geography", population_id="us")
    reform_response = client.post(
        "/us/simulation",
        json={"population_id": "us", "population_type": "geography", "policy_id": 2},
    )
    reform = reform_response.get_json()["result"]["id"]
    response = client.post(
        "/us/report",
        json={"simulation_1_id": baseline, "simulation_2_id": reform, "year": "2025"},
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["result"]["id"]


def _patch(client, resource, record_id, **fields):
    return client.patch(f"/us/{resource}", json={"id": record_id, **fields})


def _stored(session_factory, model, record_id):
    with session_factory() as session:
        record = session.get(model, record_id)
        return {
            "status": record.status,
            "output": record.output,
            "error_message": record.error_message,
            "api_version": record.api_version,
        }


_RUNS = {
    Simulation: (SimulationRun, "simulation_id"),
    ReportOutput: (ReportOutputRun, "report_output_id"),
}


def _snapshot(session_factory, model, record_id):
    """Return every column of the record and of each of its runs."""
    run_model, foreign_key = _RUNS[model]
    with session_factory() as session:
        record = session.get(model, record_id)
        runs = session.scalars(
            select(run_model)
            .where(getattr(run_model, foreign_key) == record_id)
            .order_by(run_model.run_sequence)
        )
        return (
            {
                column.key: getattr(record, column.key)
                for column in inspect(model).column_attrs
            },
            [
                tuple(
                    getattr(run, column.key)
                    for column in inspect(run_model).column_attrs
                )
                for run in runs
            ],
        )


def _current_report_for(session_factory, report_id):
    """Return the ID of the current report with an outdated report's inputs."""
    with session_factory() as session:
        outdated = session.get(ReportOutput, report_id)
        return session.scalar(
            select(ReportOutput.id).where(
                ReportOutput.id != report_id,
                ReportOutput.simulation_1_id == outdated.simulation_1_id,
                ReportOutput.year == outdated.year,
            )
        )


# Simulations


def test_anonymous_patch_cannot_change_a_complete_simulation(
    client, orm_session_factory
):
    simulation_id = _new_simulation(client)
    assert (
        _patch(
            client,
            "simulation",
            simulation_id,
            status="complete",
            output=json.dumps(HOUSEHOLD_RESULT),
        ).status_code
        == 200
    )
    verify_stored_result(orm_session_factory, Simulation, simulation_id)
    before = _snapshot(orm_session_factory, Simulation, simulation_id)

    for attack in (
        {"status": "complete", "output": FORGED_RESULT},
        {"output": FORGED_RESULT},
        {"status": "error", "error_message": "attacker-controlled failure"},
        {"error_message": "attacker-controlled note"},
        {"status": "pending"},
    ):
        response = _patch(client, "simulation", simulation_id, **attack)

        assert response.status_code == 409, attack
        body = response.get_json()
        assert body["status"] == "error"
        assert "is complete; its result cannot be changed" in body["message"]
        assert _snapshot(orm_session_factory, Simulation, simulation_id) == before

    read = client.get(f"/us/simulation/{simulation_id}").get_json()["result"]
    assert json.loads(read["output"]) == HOUSEHOLD_RESULT


def test_calculation_path_completes_and_may_repeat_its_result(
    client, orm_session_factory
):
    simulation_id = _new_simulation(client)

    completed = _patch(
        client,
        "simulation",
        simulation_id,
        status="complete",
        output=json.dumps(HOUSEHOLD_RESULT),
    )
    stored = _stored(orm_session_factory, Simulation, simulation_id)
    verify_stored_result(orm_session_factory, Simulation, simulation_id)
    snapshot = _snapshot(orm_session_factory, Simulation, simulation_id)
    # A retry, or a second browser that ran the same calculation, sends the
    # same result again; either JSON encoding of it is a repeat.
    repeats = [
        _patch(
            client,
            "simulation",
            simulation_id,
            status="complete",
            output=output,
        )
        for output in (json.dumps(HOUSEHOLD_RESULT), HOUSEHOLD_RESULT)
    ]

    assert completed.status_code == 200
    assert stored["status"] == "complete"
    assert stored["output"] == HOUSEHOLD_RESULT
    for repeat in repeats:
        assert repeat.status_code == 200
        assert json.loads(repeat.get_json()["result"]["output"]) == HOUSEHOLD_RESULT
    assert _snapshot(orm_session_factory, Simulation, simulation_id) == snapshot


def test_failed_simulation_can_be_calculated_again(client, orm_session_factory):
    simulation_id = _new_simulation(client)

    failed = _patch(
        client, "simulation", simulation_id, status="error", error_message="timeout"
    )
    completed = _patch(
        client, "simulation", simulation_id, status="complete", output=HOUSEHOLD_RESULT
    )

    assert failed.status_code == 200
    assert completed.status_code == 200
    stored = _stored(orm_session_factory, Simulation, simulation_id)
    assert stored["status"] == "complete"
    assert stored["output"] == HOUSEHOLD_RESULT


def test_stale_spm_simulation_output_is_not_final(client, orm_session_factory):
    with orm_session_factory.begin() as session:
        simulation = Simulation(
            country_id="us",
            population_id="household-stale",
            population_type="household",
            policy_id=1,
            api_version=COUNTRY_PACKAGE_VERSIONS["us"],
            status="complete",
            output={"household": {}, "spm_config": {"geography_kind": "national"}},
        )
        simulation.output_verification = result_evidence(simulation.output)
        session.add(simulation)
        session.flush()
        simulation_id = simulation.id

    response = _patch(
        client, "simulation", simulation_id, status="complete", output=HOUSEHOLD_RESULT
    )

    assert response.status_code == 200
    assert (
        _stored(orm_session_factory, Simulation, simulation_id)["output"]
        == HOUSEHOLD_RESULT
    )


def _complete_simulation_from_model(client, session_factory, version):
    simulation_id = _new_simulation(client)
    _patch(
        client, "simulation", simulation_id, status="complete", output=HOUSEHOLD_RESULT
    )
    with session_factory.begin() as session:
        simulation = session.get(Simulation, simulation_id)
        simulation.api_version = version
        simulation.output_verification = result_evidence(
            simulation.output, model_version=version
        )
    return simulation_id


@pytest.mark.parametrize("version", ["0.0.1", "historical"])
def test_result_from_an_older_model_can_be_calculated_again(
    client, orm_session_factory, version
):
    simulation_id = _complete_simulation_from_model(
        client, orm_session_factory, version
    )

    metadata = _patch(client, "simulation", simulation_id, error_message="note")
    assert metadata.status_code == 200
    assert (
        _stored(orm_session_factory, Simulation, simulation_id)["api_version"]
        == version
    )

    response = _patch(
        client, "simulation", simulation_id, status="complete", output=FORGED_RESULT
    )

    assert response.status_code == 200
    stored = _stored(orm_session_factory, Simulation, simulation_id)
    assert stored["output"] == FORGED_RESULT
    assert stored["api_version"] == version
    assert (
        _snapshot(orm_session_factory, Simulation, simulation_id)[0][
            "output_verification"
        ]
        is None
    )


def test_result_from_a_newer_model_is_final(client, orm_session_factory):
    # An older revision, such as a rollback, cannot replace a newer model's result.
    simulation_id = _complete_simulation_from_model(
        client, orm_session_factory, "99999.0.0"
    )
    before = _snapshot(orm_session_factory, Simulation, simulation_id)

    changed = _patch(
        client, "simulation", simulation_id, status="complete", output=FORGED_RESULT
    )
    repeated = _patch(
        client, "simulation", simulation_id, status="complete", output=HOUSEHOLD_RESULT
    )

    assert changed.status_code == 409
    assert repeated.status_code == 200
    assert _snapshot(orm_session_factory, Simulation, simulation_id) == before


def _seed_stored_inputs(session_factory):
    with session_factory.begin() as session:
        session.add_all(
            [
                Household(
                    id=1,
                    country_id="us",
                    api_version=COUNTRY_PACKAGE_VERSIONS["us"],
                    household_json={"people": {"you": {}}},
                    household_hash="household-hash",
                ),
                Policy(
                    id=1,
                    country_id="us",
                    api_version=COUNTRY_PACKAGE_VERSIONS["us"],
                    policy_json={},
                    policy_hash="policy-hash",
                ),
            ]
        )


def _calculate_household(session_factory, cache, income, *, cached=False):
    country = SimpleNamespace(
        metadata={
            "variables": {},
            "entities": {"person": {"plural": "people", "roles": {}}},
        },
        calculate=lambda *_args, **_kwargs: CalculationResult(
            household={"people": {"you": {"net_income": {"2025": income}}}},
            **household_result_fields(years=["2025"]),
        ),
    )
    calculation = HouseholdCalculationService(
        primary_session_factory=session_factory,
        cache=cache,
        country_provider=lambda: {"us": country},
    ).calculate_stored_household("us", 1, 1)
    assert calculation.cached == cached
    return {
        "result": calculation.household,
        "policyengine_bundle": None,
        "spm_provenance": calculation.spm_provenance,
    }


@pytest.mark.parametrize("country_upgrade", [True, False])
def test_rollout_between_calculation_and_save_keeps_old_results_correctable(
    client, orm_session_factory, calculation_cache, monkeypatch, country_upgrade
):
    _seed_stored_inputs(orm_session_factory)
    monkeypatch.setitem(COUNTRY_PACKAGE_VERSIONS, "us", "1.0.0")
    simulation_id = _new_simulation(client, population_id="0001")
    report_response = client.post(
        "/us/report", json={"simulation_1_id": simulation_id, "year": "2025"}
    )
    assert report_response.status_code == 201
    outdated_id = report_response.get_json()["result"]["id"]
    producer_generation = get_report_output_cache_version("us")
    producer_core = constants.POLICYENGINE_CORE_VERSION
    older = _calculate_household(orm_session_factory, calculation_cache, 42.0)
    # JSON.parse/JSON.stringify in the browser serializes 42.0 as 42.
    older["result"]["people"]["you"]["net_income"]["2025"] = 42

    updated_model = "2.0.0" if country_upgrade else "1.0.0"
    monkeypatch.setitem(COUNTRY_PACKAGE_VERSIONS, "us", updated_model)
    if not country_upgrade:
        monkeypatch.setattr(constants, "POLICYENGINE_CORE_VERSION", "99.0.0")
    assert get_report_output_cache_version("us") != producer_generation
    saved_old_simulation = _patch(
        client, "simulation", simulation_id, status="complete", output=json.dumps(older)
    )
    assert saved_old_simulation.status_code == 200
    assert "output_verification" not in saved_old_simulation.get_json()["result"]
    row, _ = _snapshot(orm_session_factory, Simulation, simulation_id)
    assert row["api_version"] == "1.0.0"
    assert row["output_verification"] == result_evidence(
        older,
        model_version="1.0.0",
        core_version=producer_core,
        report_cache_version=producer_generation,
    )

    old_report_output = {str(simulation_id): older}
    saved_old_report = _patch(
        client, "report", outdated_id, status="complete", output=old_report_output
    )
    assert saved_old_report.status_code == 200
    assert saved_old_report.get_json()["result"]["id"] == outdated_id
    assert "output_verification" not in saved_old_report.get_json()["result"]
    current_id = _current_report_for(orm_session_factory, outdated_id)
    row, _ = _snapshot(orm_session_factory, ReportOutput, current_id)
    assert row["api_version"] == get_report_output_cache_version("us")
    assert row["output"] == old_report_output
    assert row["output_verification"] is None

    newer = _calculate_household(orm_session_factory, calculation_cache, 55)
    saved_new_simulation = _patch(
        client, "simulation", simulation_id, status="complete", output=newer
    )
    assert saved_new_simulation.status_code == 200
    row, _ = _snapshot(orm_session_factory, Simulation, simulation_id)
    assert row["api_version"] == updated_model
    assert row["output_verification"] == result_evidence(newer)
    new_report_output = {str(simulation_id): newer}
    saved_new_report = _patch(
        client, "report", outdated_id, status="complete", output=new_report_output
    )
    assert saved_new_report.status_code == 200
    row, _ = _snapshot(orm_session_factory, ReportOutput, current_id)
    assert row["output_verification"] == result_evidence(new_report_output)

    for resource, record_id, older_output in (
        ("simulation", simulation_id, older),
        ("report", outdated_id, old_report_output),
        ("report", current_id, old_report_output),
    ):
        rejected = _patch(
            client, resource, record_id, status="complete", output=older_output
        )
        assert rejected.status_code == 409

    monkeypatch.setitem(COUNTRY_PACKAGE_VERSIONS, "us", "1.0.0")
    monkeypatch.setattr(constants, "POLICYENGINE_CORE_VERSION", producer_core)
    rollback = _patch(
        client, "simulation", simulation_id, status="complete", output=older
    )
    assert rollback.status_code == 409
    row, _ = _snapshot(orm_session_factory, Simulation, simulation_id)
    assert row["output"] == newer


def test_cached_calculation_renews_missing_verification_without_recomputing(
    client, orm_session_factory, calculation_backend, calculation_cache
):
    _seed_stored_inputs(orm_session_factory)
    simulation_id = _new_simulation(client, population_id="1")
    calculated = _calculate_household(orm_session_factory, calculation_cache, 42.0)
    keys = [
        key
        for key in calculation_backend._values
        if ":household-result-verification:" in key
    ]
    assert len(keys) == 2
    calculation_backend.delete(*keys)

    cached = _calculate_household(
        orm_session_factory, calculation_cache, 999, cached=True
    )
    assert cached == calculated
    completed = _patch(
        client, "simulation", simulation_id, status="complete", output=cached
    )
    assert completed.status_code == 200
    row, _ = _snapshot(orm_session_factory, Simulation, simulation_id)
    assert row["output_verification"] == result_evidence(calculated)

    # The browser can read an earlier Python serialization and repeat it with
    # an integral JSON number. A final result must still treat it as a retry.
    cached["result"]["people"]["you"]["net_income"]["2025"] = 42
    repeated = _patch(
        client, "simulation", simulation_id, status="complete", output=cached
    )
    assert repeated.status_code == 200


def test_older_identical_calculation_cannot_displace_current_evidence(
    client, orm_session_factory, calculation_cache, monkeypatch
):
    _seed_stored_inputs(orm_session_factory)
    monkeypatch.setitem(COUNTRY_PACKAGE_VERSIONS, "us", "2.0.0")
    simulation_id = _new_simulation(client, population_id="1")
    current = _calculate_household(orm_session_factory, calculation_cache, 42)
    with monkeypatch.context() as older_runtime:
        older_runtime.setitem(COUNTRY_PACKAGE_VERSIONS, "us", "1.0.0")
        older = _calculate_household(orm_session_factory, calculation_cache, 42)
    assert current == older

    saved = _patch(
        client, "simulation", simulation_id, status="complete", output=current
    )
    assert saved.status_code == 200
    row, _ = _snapshot(orm_session_factory, Simulation, simulation_id)
    assert row["api_version"] == "2.0.0"
    assert row["output_verification"] == result_evidence(current)
    assert (
        _patch(client, "simulation", simulation_id, output=FORGED_RESULT).status_code
        == 409
    )


def test_completed_result_without_matching_server_evidence_is_correctable(
    client, orm_session_factory, calculation_cache
):
    _seed_stored_inputs(orm_session_factory)
    output = _calculate_household(orm_session_factory, calculation_cache, 42)
    different_household = _new_simulation(client, population_id="2")

    saved = _patch(
        client, "simulation", different_household, status="complete", output=output
    )
    assert saved.status_code == 200
    row, _ = _snapshot(orm_session_factory, Simulation, different_household)
    assert row["output_verification"] is None
    corrected = _patch(
        client,
        "simulation",
        different_household,
        status="complete",
        output=HOUSEHOLD_RESULT,
    )
    assert corrected.status_code == 200


@pytest.mark.parametrize(
    ("resource", "model"), [("simulation", Simulation), ("report", ReportOutput)]
)
def test_marker_for_an_old_value_does_not_make_a_replacement_final(
    client, orm_session_factory, resource, model
):
    record_id = (
        _new_simulation(client) if resource == "simulation" else _new_report(client)
    )
    initial = _patch(
        client, resource, record_id, status="complete", output={"value": 1}
    )
    assert initial.status_code == 200
    verify_stored_result(orm_session_factory, model, record_id)

    # A revision without verification columns can update the output in place.
    with orm_session_factory.begin() as session:
        session.get(model, record_id).output = {"value": 2}
    repaired = _patch(
        client, resource, record_id, status="complete", output={"value": 3}
    )

    assert repaired.status_code == 200
    row, _ = _snapshot(orm_session_factory, model, record_id)
    assert row["output"] == {"value": 3}
    assert row["output_verification"] is None


def test_verified_boolean_replaces_equal_unverified_number_in_storage(
    client, orm_session_factory, calculation_cache
):
    _seed_stored_inputs(orm_session_factory)
    simulation_id = _new_simulation(client, population_id="1")
    report_response = client.post(
        "/us/report", json={"simulation_1_id": simulation_id, "year": "2025"}
    )
    assert report_response.status_code == 201
    report_id = report_response.get_json()["result"]["id"]
    verified = _calculate_household(orm_session_factory, calculation_cache, income=True)
    provisional = deepcopy(verified)
    provisional["result"]["people"]["you"]["net_income"]["2025"] = 1

    for output in (provisional, verified):
        assert (
            _patch(
                client, "simulation", simulation_id, status="complete", output=output
            ).status_code
            == 200
        )
        assert (
            _patch(
                client,
                "report",
                report_id,
                status="complete",
                output={str(simulation_id): output},
            ).status_code
            == 200
        )

    with orm_session_factory() as session:
        simulation = session.get(Simulation, simulation_id)
        report = session.get(ReportOutput, report_id)
        simulation_run = session.get(SimulationRun, simulation.latest_successful_run_id)
        report_run = session.get(ReportOutputRun, report.latest_successful_run_id)
        for output in (
            simulation.output,
            simulation_run.output,
            report.output[str(simulation_id)],
            report_run.output[str(simulation_id)],
        ):
            assert output["result"]["people"]["you"]["net_income"]["2025"] is True
        assert simulation.output_verification == result_evidence(verified)
        assert report.output_verification == result_evidence(
            {str(simulation_id): verified}
        )


# Reports


def test_anonymous_patch_cannot_change_a_complete_report(client, orm_session_factory):
    report_id = _new_report(client)
    assert (
        _patch(
            client,
            "report",
            report_id,
            status="complete",
            output=json.dumps({"household": 1}),
        ).status_code
        == 200
    )
    verify_stored_result(orm_session_factory, ReportOutput, report_id)
    before = _snapshot(orm_session_factory, ReportOutput, report_id)

    for attack in (
        {"status": "complete", "output": {"household": 2}},
        {"status": "error", "error_message": "attacker-controlled failure"},
        {"status": "running"},
        {"status": "pending"},
        {"output": {"household": 2}},
    ):
        response = _patch(client, "report", report_id, **attack)

        assert response.status_code == 409, attack
        assert (
            "is complete; its result cannot be changed"
            in (response.get_json()["message"])
        )
        assert _snapshot(orm_session_factory, ReportOutput, report_id) == before

    repeat = _patch(
        client, "report", report_id, status="complete", output={"household": 1}
    )
    assert repeat.status_code == 200
    assert _snapshot(orm_session_factory, ReportOutput, report_id) == before


def test_completed_us_economy_report_compares_its_canonical_result(
    client, orm_session_factory
):
    report_id = _new_economy_report(client)

    completed = _patch(
        client, "report", report_id, status="complete", output=economy_output(42)
    )
    verify_stored_result(orm_session_factory, ReportOutput, report_id)
    repeated = _patch(
        client,
        "report",
        report_id,
        status="complete",
        output=json.dumps(economy_output(42)),
    )
    changed = _patch(
        client, "report", report_id, status="complete", output=economy_output(43)
    )

    assert completed.status_code == 200
    assert repeated.status_code == 200
    assert changed.status_code == 409
    assert _stored(orm_session_factory, ReportOutput, report_id)["output"] == (
        economy_output(42)
    )


@pytest.mark.parametrize("output", [42, {"kind": "budgetWindow", "annualImpacts": []}])
def test_valid_us_economy_output_can_repair_an_invalid_completed_report(
    client, orm_session_factory, output
):
    report_id = _new_economy_report(client)
    completed = _patch(
        client, "report", report_id, status="complete", output=economy_output(42)
    )
    assert completed.status_code == 200
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        report.output = output
        report.output_verification = result_evidence(output)
        session.get(ReportOutputRun, report.latest_successful_run_id).output = output
    before = _snapshot(orm_session_factory, ReportOutput, report_id)

    reopened = _patch(client, "report", report_id, status="pending")
    invalid = _patch(
        client, "report", report_id, status="complete", output={"budgetary_impact": 43}
    )

    assert reopened.status_code == 409
    assert invalid.status_code == 400
    assert _snapshot(orm_session_factory, ReportOutput, report_id) == before

    repaired = _patch(
        client, "report", report_id, status="complete", output=economy_output(43)
    )
    assert repaired.status_code == 200
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        run = session.get(ReportOutputRun, report.latest_successful_run_id)
        assert report.output == run.output == economy_output(43)

    verify_stored_result(orm_session_factory, ReportOutput, report_id)
    saved = _snapshot(orm_session_factory, ReportOutput, report_id)
    refused = _patch(
        client, "report", report_id, status="complete", output=economy_output(44)
    )
    invalid = _patch(
        client, "report", report_id, status="complete", output={"budgetary_impact": 44}
    )
    assert refused.status_code == 409
    assert invalid.status_code == 400
    assert _snapshot(orm_session_factory, ReportOutput, report_id) == saved


def test_historical_economy_completion_with_no_evidence_stays_correctable(
    client, orm_session_factory
):
    report_id = _new_economy_report(client)
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        report.status = "complete"
        report.output = {"kind": "budgetWindow", "annualImpacts": []}
    for impact in (42, 43):
        output = economy_output(impact)
        completed = _patch(
            client, "report", report_id, status="complete", output=output
        )
        assert completed.status_code == 200
        row, _ = _snapshot(orm_session_factory, ReportOutput, report_id)
        assert row["output"] == output
        assert row["output_verification"] is None


def _outdated_complete_report(client):
    with patch(
        "policyengine_api.services.report_output_service.get_report_output_cache_version",
        return_value="outdated",
    ):
        report_id = _new_report(client)
        _patch(client, "report", report_id, status="complete", output={"household": 1})
    return report_id


def test_update_to_an_outdated_report_id_completes_its_current_equivalent(
    client, orm_session_factory
):
    outdated_id = _outdated_complete_report(client)
    outdated_before = _snapshot(orm_session_factory, ReportOutput, outdated_id)
    # Reads serve the current equivalent, still pending, under the requested ID.
    read = client.get(f"/us/report/{outdated_id}").get_json()["result"]
    current_id = _current_report_for(orm_session_factory, outdated_id)

    response = _patch(
        client, "report", outdated_id, status="complete", output={"household": 2}
    )

    assert read["id"] == outdated_id
    assert read["status"] == "pending"
    assert response.status_code == 200
    assert response.get_json()["result"]["id"] == outdated_id
    assert _stored(orm_session_factory, ReportOutput, current_id)["output"] == {
        "household": 2
    }
    assert _snapshot(orm_session_factory, ReportOutput, outdated_id) == outdated_before
    reread = client.get(f"/us/report/{outdated_id}").get_json()["result"]
    assert reread["status"] == "complete"
    assert json.loads(reread["output"]) == {"household": 2}


def test_outdated_report_id_cannot_reopen_its_complete_current_equivalent(
    client, orm_session_factory
):
    outdated_id = _outdated_complete_report(client)
    _patch(client, "report", outdated_id, status="complete", output={"household": 2})
    current_id = _current_report_for(orm_session_factory, outdated_id)
    verify_stored_result(orm_session_factory, ReportOutput, current_id)
    before = _snapshot(orm_session_factory, ReportOutput, current_id)

    response = _patch(
        client, "report", outdated_id, status="complete", output={"household": 3}
    )

    assert response.status_code == 409
    assert _snapshot(orm_session_factory, ReportOutput, current_id) == before


def test_repeat_through_outdated_report_id_leaves_historical_columns_unchanged(
    client, orm_session_factory
):
    outdated_id = _outdated_complete_report(client)
    output = {"household": 2}
    assert (
        _patch(
            client, "report", outdated_id, status="complete", output=output
        ).status_code
        == 200
    )
    current_id = _current_report_for(orm_session_factory, outdated_id)
    verify_stored_result(orm_session_factory, ReportOutput, current_id)
    with orm_session_factory.begin() as session:
        session.get(ReportOutput, current_id).report_spec_json = None
    before = _snapshot(orm_session_factory, ReportOutput, current_id)

    repeated = _patch(client, "report", outdated_id, status="complete", output=output)

    assert repeated.status_code == 200
    assert repeated.get_json()["result"]["id"] == outdated_id
    assert _snapshot(orm_session_factory, ReportOutput, current_id) == before


def test_server_started_report_rerun_is_not_final(client, orm_session_factory):
    report_id = _new_report(client)
    _patch(client, "report", report_id, status="complete", output={"household": 1})
    verify_stored_result(orm_session_factory, ReportOutput, report_id)
    with orm_session_factory.begin() as session:
        rerun = ReportRunService().create_report_output_run(
            session, report_id, NewReportOutputRun(trigger_type="rerun")
        )
        session.get(ReportOutput, report_id).active_run_id = rerun.id

    read = client.get(f"/us/report/{report_id}")
    assert read.status_code == 200
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        assert report.active_run_id == rerun.id
        assert session.get(ReportOutputRun, rerun.id).status == "pending"

    running = _patch(client, "report", report_id, status="running")
    completed = _patch(
        client, "report", report_id, status="complete", output={"household": 2}
    )

    assert running.status_code == 200
    assert completed.status_code == 200
    assert _stored(orm_session_factory, ReportOutput, report_id)["output"] == {
        "household": 2
    }


@pytest.mark.parametrize("output", [42, {"kind": "budgetWindow", "annualImpacts": []}])
def test_us_economy_completion_requires_a_result_with_provenance(
    client, orm_session_factory, output
):
    report_id = _new_economy_report(client)
    before = _snapshot(orm_session_factory, ReportOutput, report_id)

    response = _patch(client, "report", report_id, status="complete", output=output)

    assert response.status_code == 400
    assert _snapshot(orm_session_factory, ReportOutput, report_id) == before


# Malformed updates


@pytest.mark.parametrize("resource", ["simulation", "report"])
def test_completion_needs_an_output(client, orm_session_factory, resource):
    record_id = (
        _new_simulation(client) if resource == "simulation" else _new_report(client)
    )
    model = Simulation if resource == "simulation" else ReportOutput
    before = _snapshot(orm_session_factory, model, record_id)

    responses = [
        _patch(client, resource, record_id, status="complete", output=output)
        for output in ("null", None)
    ]

    assert [response.status_code for response in responses] == [400, 400]
    assert _snapshot(orm_session_factory, model, record_id) == before


@pytest.mark.parametrize("resource", ["simulation", "report"])
def test_update_body_must_be_an_object(client, resource):
    assert client.patch(f"/us/{resource}", json=[]).status_code == 400


@pytest.mark.parametrize("resource", ["simulation", "report"])
@pytest.mark.parametrize("record_id", [1.0, True, None, "1.0", "not-an-id"])
def test_update_needs_an_integer_id(client, resource, record_id):
    response = _patch(
        client, resource, record_id, status="complete", output={"value": 1}
    )

    assert response.status_code == 400
    expected = "id must be an integer"
    if resource == "report":
        expected += " or a decimal string"
    assert response.get_json()["message"] == f"400 Bad Request: {expected}"


def test_simulation_update_refuses_a_decimal_string_id(client):
    response = _patch(client, "simulation", "1", status="complete", output={"value": 1})
    assert response.status_code == 400


def test_report_decimal_string_id_obeys_finality(client, orm_session_factory):
    report_id = _new_report(client)
    completed = _patch(
        client, "report", str(report_id), status="complete", output={"value": 1}
    )
    verify_stored_result(orm_session_factory, ReportOutput, report_id)
    repeated = _patch(
        client, "report", report_id, status="complete", output={"value": 1}
    )
    changed = _patch(
        client, "report", str(report_id), status="complete", output={"value": 2}
    )
    assert completed.status_code == repeated.status_code == 200
    assert completed.get_json()["result"]["id"] == report_id
    assert changed.status_code == 409


@pytest.mark.parametrize("resource", ["simulation", "report"])
def test_complete_record_without_output_can_be_completed(
    client, orm_session_factory, resource
):
    record_id = (
        _new_simulation(client) if resource == "simulation" else _new_report(client)
    )
    model = Simulation if resource == "simulation" else ReportOutput
    with orm_session_factory.begin() as session:
        session.get(model, record_id).status = "complete"

    response = _patch(
        client, resource, record_id, status="complete", output={"value": 1}
    )

    assert response.status_code == 200
    assert _stored(orm_session_factory, model, record_id)["output"] == {"value": 1}


@pytest.mark.parametrize("resource", ["simulation", "report"])
def test_json_string_output_repeats_as_itself(client, orm_session_factory, resource):
    record_id = (
        _new_simulation(client) if resource == "simulation" else _new_report(client)
    )
    model = Simulation if resource == "simulation" else ReportOutput
    output = json.dumps("1")

    completed = _patch(client, resource, record_id, status="complete", output=output)
    verify_stored_result(orm_session_factory, model, record_id)
    snapshot = _snapshot(orm_session_factory, model, record_id)
    repeated = _patch(client, resource, record_id, status="complete", output=output)
    changed = _patch(client, resource, record_id, status="complete", output=1)

    assert (completed.status_code, repeated.status_code) == (200, 200)
    assert changed.status_code == 409
    assert _stored(orm_session_factory, model, record_id)["output"] == "1"
    assert _snapshot(orm_session_factory, model, record_id) == snapshot


@pytest.mark.parametrize("resource", ["simulation", "report"])
def test_completed_json_numbers_and_booleans_are_distinct(
    client, orm_session_factory, resource
):
    record_id = (
        _new_simulation(client) if resource == "simulation" else _new_report(client)
    )
    completed = _patch(
        client, resource, record_id, status="complete", output={"value": 1}
    )
    model = Simulation if resource == "simulation" else ReportOutput
    verify_stored_result(orm_session_factory, model, record_id)
    changed = _patch(
        client, resource, record_id, status="complete", output={"value": True}
    )

    assert completed.status_code == 200
    assert changed.status_code == 409


# Properties over every update sequence


_OUTPUTS = (
    {"value": 1},
    {"value": 2},
    {"nested": {"values": [1, 2.5, None]}},
    [1, 2],
    "1",
    1,
)
_output_values = st.one_of(
    st.none(),
    st.just("null"),
    st.sampled_from(_OUTPUTS),
    st.sampled_from(_OUTPUTS).map(json.dumps),
)


def _update(statuses):
    return st.fixed_dictionaries(
        {},
        optional={
            "status": st.one_of(st.none(), st.sampled_from(statuses)),
            "output": _output_values,
            "error_message": st.one_of(st.none(), st.sampled_from(["a", "b"])),
        },
    )


def _updates(statuses):
    """Any updates, then a completion, then any updates or repeats of it."""

    @st.composite
    def sequences(draw):
        completion = {
            "status": "complete",
            "output": draw(st.sampled_from(_OUTPUTS)),
        }
        later = st.one_of(
            _update(statuses),
            st.just(completion),
            st.just({**completion, "output": json.dumps(completion["output"])}),
        )
        return [
            *draw(st.lists(_update(statuses), max_size=5)),
            completion,
            *draw(st.lists(later, max_size=6)),
        ]

    return sequences()


def _decoded(output):
    return json.loads(output) if isinstance(output, str) else output


def _expected_response(model, update, *, running_allowed):
    """Return the status code and next record state the route should produce."""
    values = {key: value for key, value in update.items() if value is not None}
    if "output" in values:
        values["output"] = _decoded(values["output"])
        if values["output"] is None:
            del values["output"]
    if values.get("status") == "complete" and "output" not in values:
        return 400, model
    if not values:
        return 400, model
    if model["status"] == "complete" and model["output"] is not None:
        changed = any(model[field] != value for field, value in values.items())
        return (409 if changed else 200), model
    if values.get("status") == "running" and not running_allowed(model):
        return 400, model
    return 200, {**model, **values}


@dataclass(frozen=True)
class _UpdatedResource:
    """A PATCH route, its record model and when its records may be marked running."""

    path: str
    model: type
    running_allowed: Callable[[dict], bool]


SIMULATIONS = _UpdatedResource("simulation", Simulation, lambda _record: False)
# A report's one run mirrors its status, so it can be marked running only while
# that run is still pending or running.
REPORTS = _UpdatedResource(
    "report",
    ReportOutput,
    lambda record: record["status"] in {"pending", "running"},
)


def _check_update_sequence(client, session_factory, resource, record_id, updates):
    model = {"status": "pending", "output": None, "error_message": None}
    completed_record = None
    for update in updates:
        response = _patch(client, resource.path, record_id, **update)
        expected_code, model = _expected_response(
            model, update, running_allowed=resource.running_allowed
        )
        stored = _stored(session_factory, resource.model, record_id)
        if completed_record is None and stored["status"] == "complete":
            verify_stored_result(session_factory, resource.model, record_id)
        snapshot = _snapshot(session_factory, resource.model, record_id)

        assert response.status_code == expected_code, (update, response.get_json())
        assert {field: stored[field] for field in model} == model
        if completed_record is not None:
            # Once complete, nothing an update sends changes the record or its runs.
            assert snapshot == completed_record
        elif stored["status"] == "complete":
            completed_record = snapshot
            event(f"{resource.path} completed")


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(updates=_updates(["pending", "complete", "error"]))
def test_every_simulation_update_sequence_keeps_a_complete_result(
    client, orm_session_factory, updates
):
    _check_update_sequence(
        client, orm_session_factory, SIMULATIONS, _new_simulation(client), updates
    )


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(updates=_updates(["pending", "running", "complete", "error"]))
def test_every_report_update_sequence_keeps_a_complete_result(
    client, orm_session_factory, updates
):
    _check_update_sequence(
        client, orm_session_factory, REPORTS, _new_report(client), updates
    )

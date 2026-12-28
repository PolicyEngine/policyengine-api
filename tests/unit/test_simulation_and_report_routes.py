"""Route behavior for simulation and report lifecycle operations."""

import json
from datetime import datetime

import pytest
from flask import Flask
from sqlalchemy import inspect, select

from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data.v1_models import (
    ReportOutput,
    ReportOutputRun,
    Simulation,
    SimulationRun,
)
from policyengine_api.routes.report_output_routes import (
    report_output_bp,
    report_output_service,
)
from policyengine_api.routes.simulation_routes import simulation_bp
from policyengine_api.services.report_output_service import ReportOutputService
from policyengine_api.services.report_run_service import (
    NewReportOutputRun,
    ReportRunService,
)
from policyengine_api.services.simulation_service import SimulationService
from tests.fixtures.services.report_output_fixtures import (
    FinishedImpacts,
    insert_outdated_report_output,
)

simulation_service = SimulationService()
report_service = ReportOutputService()
run_service = ReportRunService()


def create_test_client() -> Flask:
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(simulation_bp)
    app.register_blueprint(report_output_bp)
    return app.test_client()


def create_simulation(
    factory,
    *,
    population_id="household-1",
    policy_id=1,
    population_type="household",
):
    simulation = (
        SimulationService(factory)
        .get_or_create_simulation("us", population_id, population_type, policy_id)
        .simulation
    )
    return simulation.id


def compact_spm_report_output() -> dict:
    receipt = {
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
    return {
        "spm_provenance": {
            "schema_version": "canonical-spm-comparison-v2",
            "baseline": {"receipt": receipt, "execution_count": 1},
            "reform": {"receipt": receipt, "execution_count": 1},
        },
    }


def create_report(factory, simulation_id):
    report = (
        ReportOutputService(factory)
        .create_or_reuse_report_output("us", simulation_id, year="2025")
        .view.report_output
    )
    return report.id


def test_create_simulation_existing_row_repairs_dual_write_state(
    orm_session_factory,
):
    with orm_session_factory.begin() as session:
        simulation = Simulation(
            country_id="us",
            api_version="old",
            population_id="household-route-repair",
            population_type="household",
            policy_id=40,
            status="pending",
        )
        session.add(simulation)
        session.flush()
        simulation_id = simulation.id

    response = create_test_client().post(
        "/us/simulation",
        json={
            "population_id": "household-route-repair",
            "population_type": "household",
            "policy_id": 40,
        },
    )

    assert response.status_code == 200
    assert response.get_json()["result"]["id"] == simulation_id
    with orm_session_factory() as session:
        simulation = session.get(Simulation, simulation_id)
        assert simulation.simulation_spec_json is not None
        assert simulation.active_run_id is not None


def test_create_report_existing_row_repairs_dual_write_state(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=41)
    with orm_session_factory.begin() as session:
        report = ReportOutput(
            country_id="us",
            simulation_1_id=simulation_id,
            simulation_2_id=None,
            api_version=get_report_output_cache_version("us"),
            status="pending",
            year="2025",
        )
        session.add(report)
        session.flush()
        report_id = report.id

    response = create_test_client().post(
        "/us/report",
        json={"simulation_1_id": simulation_id, "year": "2025"},
    )

    assert response.status_code == 200
    assert response.get_json()["result"]["id"] == report_id
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        assert report.report_spec_json is not None
        assert report.active_run_id is not None


def test_report_post_returns_run_timestamps_for_new_and_existing(
    orm_session_factory,
):
    simulation_id = create_simulation(orm_session_factory, policy_id=42)
    client = create_test_client()

    created = client.post(
        "/us/report", json={"simulation_1_id": simulation_id, "year": "2025"}
    )
    existing = client.post(
        "/us/report", json={"simulation_1_id": simulation_id, "year": "2025"}
    )

    assert created.status_code == 201
    assert existing.status_code == 200
    for response in (created, existing):
        result = response.get_json()["result"]
        assert result["requested_at"] is not None
        assert result["started_at"] is None
        assert result["finished_at"] is None


def test_report_post_rejects_missing_linked_simulations(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=43)
    client = create_test_client()

    missing_primary = client.post(
        "/us/report", json={"simulation_1_id": 999999, "year": "2025"}
    )
    missing_secondary = client.post(
        "/us/report",
        json={
            "simulation_1_id": simulation_id,
            "simulation_2_id": 999999,
            "year": "2025",
        },
    )

    assert missing_primary.status_code == 400
    assert missing_secondary.status_code == 400


def test_simulation_routes_scope_reads_and_writes_to_country(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=44)
    client = create_test_client()

    assert client.get(f"/uk/simulation/{simulation_id}").status_code == 404
    response = client.patch(
        "/uk/simulation",
        json={"id": simulation_id, "status": "complete", "output": {"bad": True}},
    )

    assert response.status_code == 404
    with orm_session_factory() as session:
        assert session.get(Simulation, simulation_id).status == "pending"


def test_report_routes_scope_reads_and_writes_to_country(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=45)
    report_id = create_report(orm_session_factory, simulation_id)
    client = create_test_client()

    assert client.get(f"/uk/report/{report_id}").status_code == 404
    response = client.patch(
        "/uk/report",
        json={"id": report_id, "status": "complete", "output": {"bad": True}},
    )

    assert response.status_code == 404
    with orm_session_factory() as session:
        assert session.get(ReportOutput, report_id).status == "pending"


def test_report_get_serializes_display_run_timestamps(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=46)
    report_id = create_report(orm_session_factory, simulation_id)
    ReportOutputService(orm_session_factory).update_report_output(
        "us", report_id, status="complete", output={"ok": True}
    )
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        run = session.get(ReportOutputRun, report.latest_successful_run_id)
        run.requested_at = datetime(2026, 5, 4, 12, 0)
        run.started_at = datetime(2026, 5, 4, 12, 1)
        run.finished_at = datetime(2026, 5, 4, 12, 2)

    result = create_test_client().get(f"/us/report/{report_id}").get_json()["result"]

    assert result["requested_at"] == "2026-05-04T12:00:00Z"
    assert result["started_at"] == "2026-05-04T12:01:00Z"
    assert result["finished_at"] == "2026-05-04T12:02:00Z"


def test_report_patch_updates_active_rerun_and_preserves_success(
    orm_session_factory,
):
    simulation_id = create_simulation(orm_session_factory, policy_id=47)
    report_id = create_report(orm_session_factory, simulation_id)
    ReportOutputService(orm_session_factory).update_report_output(
        "us", report_id, status="complete", output={"old": True}
    )
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        successful_id = report.latest_successful_run_id
        rerun = run_service.create_report_output_run(
            session, report_id, NewReportOutputRun(trigger_type="rerun")
        )
        report.active_run_id = rerun.id
        rerun_id = rerun.id

    running = create_test_client().patch(
        "/us/report", json={"id": report_id, "status": "running"}
    )
    failed = create_test_client().patch(
        "/us/report",
        json={"id": report_id, "status": "error", "error_message": "failed"},
    )

    assert running.status_code == 200
    assert running.get_json()["result"]["started_at"] is not None
    assert failed.status_code == 200
    assert failed.get_json()["result"]["finished_at"] is not None
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        rerun = session.get(ReportOutputRun, rerun_id)
        assert report.latest_successful_run_id == successful_id
        assert rerun.status == "error"


def test_report_patch_complete_promotes_active_rerun(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=48)
    report_id = create_report(orm_session_factory, simulation_id)
    ReportOutputService(orm_session_factory).update_report_output(
        "us", report_id, status="complete", output={"old": True}
    )
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        rerun = run_service.create_report_output_run(
            session, report_id, NewReportOutputRun(trigger_type="rerun")
        )
        report.active_run_id = rerun.id
        rerun_id = rerun.id

    response = create_test_client().patch(
        "/us/report",
        json={"id": report_id, "status": "complete", "output": {"new": True}},
    )

    assert response.status_code == 200
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        assert report.active_run_id is None
        assert report.latest_successful_run_id == rerun_id


LATER_UPDATES = [
    {"status": "complete", "output": {"later": True}},
    {"output": {"later": True}},
    {"status": "error", "error_message": "It failed"},
    {"status": "pending"},
    {"error_message": "It failed"},
]


def stored_record(orm_session_factory, model, run_model, record_id):
    """Return every stored column of the record and of its runs."""

    def columns(row):
        attributes = inspect(row).mapper.column_attrs
        return {column.key: getattr(row, column.key) for column in attributes}

    owner = (
        run_model.simulation_id
        if run_model is SimulationRun
        else run_model.report_output_id
    )
    with orm_session_factory() as session:
        runs = session.scalars(
            select(run_model).where(owner == record_id).order_by(run_model.run_sequence)
        )
        return columns(session.get(model, record_id)), [columns(run) for run in runs]


@pytest.mark.parametrize("update", LATER_UPDATES, ids="+".join)
def test_a_complete_simulation_keeps_its_result(orm_session_factory, update):
    simulation_id = create_simulation(
        orm_session_factory,
        population_id="us",
        policy_id=60,
        population_type="geography",
    )
    client = create_test_client()
    first = client.patch(
        "/us/simulation",
        json={"id": simulation_id, "status": "complete", "output": {"first": True}},
    )
    before = stored_record(
        orm_session_factory, Simulation, SimulationRun, simulation_id
    )

    later = client.patch("/us/simulation", json={"id": simulation_id, **update})

    assert first.get_json()["message"] == "Simulation updated successfully"
    assert later.status_code == 200
    assert later.get_json()["message"] == "Simulation already complete; nothing changed"
    assert later.get_json()["result"] == first.get_json()["result"]
    assert (
        stored_record(orm_session_factory, Simulation, SimulationRun, simulation_id)
        == before
    )


@pytest.mark.parametrize(
    "update", [*LATER_UPDATES, {"status": "running"}], ids="+".join
)
def test_a_complete_report_keeps_its_result(orm_session_factory, update):
    simulation_id = create_simulation(orm_session_factory, policy_id=61)
    report_id = create_report(orm_session_factory, simulation_id)
    client = create_test_client()
    first = client.patch(
        "/us/report",
        json={"id": report_id, "status": "complete", "output": {"first": True}},
    )
    before = stored_record(
        orm_session_factory, ReportOutput, ReportOutputRun, report_id
    )

    later = client.patch("/us/report", json={"id": report_id, **update})

    assert first.get_json()["message"] == "Report output updated successfully"
    assert later.status_code == 200
    assert (
        later.get_json()["message"] == "Report output already complete; nothing changed"
    )
    assert later.get_json()["result"] == first.get_json()["result"]
    assert (
        stored_record(orm_session_factory, ReportOutput, ReportOutputRun, report_id)
        == before
    )


@pytest.mark.parametrize("output", [None, {}, []], ids=["null", "object", "list"])
def test_a_complete_record_without_a_result_still_takes_one(
    orm_session_factory, output
):
    simulation_id = create_simulation(orm_session_factory, policy_id=63)
    report_id = create_report(orm_session_factory, simulation_id)
    client = create_test_client()

    for path, record_id, model in (
        ("/us/simulation", simulation_id, Simulation),
        ("/us/report", report_id, ReportOutput),
    ):
        with orm_session_factory.begin() as session:
            stored = session.get(model, record_id)
            stored.status, stored.output, stored.active_run_id = (
                "complete",
                output,
                None,
            )

        completed = client.patch(
            path, json={"id": record_id, "status": "complete", "output": {"ok": True}}
        )

        assert completed.get_json()["message"].endswith("updated successfully")
        with orm_session_factory() as session:
            assert session.get(model, record_id).output == {"ok": True}


def test_a_failed_record_still_takes_a_result(orm_session_factory):
    simulation_id = create_simulation(orm_session_factory, policy_id=62)
    report_id = create_report(orm_session_factory, simulation_id)
    client = create_test_client()

    for path, record_id, model in (
        ("/us/simulation", simulation_id, Simulation),
        ("/us/report", report_id, ReportOutput),
    ):
        failed = client.patch(
            path, json={"id": record_id, "status": "error", "error_message": "Failed"}
        )
        completed = client.patch(
            path, json={"id": record_id, "status": "complete", "output": {"ok": True}}
        )

        assert failed.status_code == completed.status_code == 200
        assert completed.get_json()["message"].endswith("updated successfully")
        with orm_session_factory() as session:
            stored = session.get(model, record_id)
            assert (stored.status, stored.output) == ("complete", {"ok": True})


def test_report_patch_rejects_legacy_spm_output_before_persistence(
    orm_session_factory, monkeypatch
):
    baseline_id = create_simulation(
        orm_session_factory,
        population_id="us",
        policy_id=50,
        population_type="geography",
    )
    reform_id = create_simulation(
        orm_session_factory,
        population_id="us",
        policy_id=51,
        population_type="geography",
    )
    report_id = (
        ReportOutputService(orm_session_factory)
        .create_or_reuse_report_output("us", baseline_id, reform_id, "2025")
        .view.report_output.id
    )
    legacy = compact_spm_report_output()
    receipt = legacy["spm_provenance"]["baseline"]["receipt"]
    legacy["spm_provenance"] = {
        "baseline": [receipt],
        "reform": [receipt],
    }

    monkeypatch.setattr(
        report_output_service, "_finished_impacts", FinishedImpacts(legacy)
    )
    response = create_test_client().patch(
        "/us/report",
        json={"id": report_id, "status": "complete", "output": {"sent": True}},
    )

    assert response.status_code == 400
    with orm_session_factory() as session:
        report = session.get(ReportOutput, report_id)
        assert report.status == "pending"
        assert report.output is None


def test_simulation_v1_routes_keep_json_fields_as_strings(orm_session_factory):
    simulation_id = create_simulation(
        orm_session_factory,
        population_id="us",
        policy_id=49,
        population_type="geography",
    )
    output = {"result": "ok", "values": [1, 2, 3]}

    patched = create_test_client().patch(
        "/us/simulation",
        json={"id": simulation_id, "status": "complete", "output": output},
    )
    fetched = create_test_client().get(f"/us/simulation/{simulation_id}")

    for response in (patched, fetched):
        result = response.get_json()["result"]
        assert isinstance(result["output"], str)
        assert json.loads(result["output"]) == output
        assert isinstance(result["simulation_spec_json"], str)
    with orm_session_factory() as session:
        simulation = session.get(Simulation, simulation_id)
        assert simulation.output == output
        assert isinstance(simulation.simulation_spec_json, dict)


def test_report_patch_with_outdated_id_completes_the_report_get_serves(
    orm_session_factory, monkeypatch
):
    simulation_ids = [
        SimulationService(orm_session_factory)
        .get_or_create_simulation("uk", "uk", "geography", policy_id)
        .simulation.id
        for policy_id in (1, 2)
    ]
    outdated_id = insert_outdated_report_output(
        orm_session_factory,
        monkeypatch,
        country_id="uk",
        simulation_1_id=simulation_ids[0],
        simulation_2_id=simulation_ids[1],
        year="2027",
        output={"outdated": True},
    )
    monkeypatch.setattr(
        report_output_service, "_finished_impacts", FinishedImpacts({"current": True})
    )
    client = create_test_client()
    served = client.get(f"/uk/report/{outdated_id}").get_json()["result"]
    assert served["status"] == "pending"

    response = client.patch(
        "/uk/report",
        json={"id": outdated_id, "status": "complete", "output": {"current": True}},
    )

    assert response.status_code == 200
    assert response.get_json()["result"]["id"] == outdated_id
    reopened = client.get(f"/uk/report/{outdated_id}").get_json()["result"]
    assert reopened["id"] == outdated_id
    assert reopened["status"] == "complete"
    assert json.loads(reopened["output"]) == {"current": True}


def test_report_patch_with_outdated_id_as_a_string_returns_the_integer_id(
    orm_session_factory, monkeypatch
):
    simulation_ids = [
        SimulationService(orm_session_factory)
        .get_or_create_simulation("uk", "uk", "geography", policy_id)
        .simulation.id
        for policy_id in (1, 2)
    ]
    outdated_id = insert_outdated_report_output(
        orm_session_factory,
        monkeypatch,
        country_id="uk",
        simulation_1_id=simulation_ids[0],
        simulation_2_id=simulation_ids[1],
        year="2027",
        output={"outdated": True},
    )
    monkeypatch.setattr(
        report_output_service, "_finished_impacts", FinishedImpacts({"current": True})
    )
    client = create_test_client()

    response = client.patch(
        "/uk/report",
        json={
            "id": str(outdated_id),
            "status": "complete",
            "output": {"current": True},
        },
    )

    assert response.status_code == 200
    assert response.get_json()["result"]["id"] == outdated_id

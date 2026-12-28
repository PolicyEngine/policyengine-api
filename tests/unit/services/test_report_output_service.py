import pytest
from sqlalchemy import func, inspect, select, update

from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data.v1_models import ReportOutput, ReportOutputRun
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

run_service = ReportRunService()
SPM_CONFIG = {
    "forecast_content_sha256": "a" * 64,
    "scenario": "ce_trend",
    "geography_kind": "national",
    "geography_id": None,
    "county_vintage": "2020",
    "as_of": None,
}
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


def compact_economy_output() -> dict:
    return {
        "spm_provenance": {
            "schema_version": "canonical-spm-comparison-v2",
            "baseline": {"receipt": SPM_RECEIPT, "execution_count": 2},
            "reform": {"receipt": SPM_RECEIPT, "execution_count": 2},
        },
        "budgetary_impact": 42,
    }


@pytest.fixture
def service(orm_session_factory):
    return ReportOutputService(orm_session_factory, FinishedImpacts())


def complete_economy_report(service, country_id, report_id, result):
    """Complete the report when ``result`` is the API's own finished calculation."""
    service._finished_impacts.result = result
    return service.update_report_output(
        country_id, report_id, status="complete", output={"sent": "by the client"}
    )


def create_simulation(
    orm_session_factory,
    *,
    country_id="us",
    policy_id=1,
    population_id="household-1",
    population_type="household",
):
    return (
        SimulationService(orm_session_factory)
        .get_or_create_simulation(
            country_id=country_id,
            population_id=population_id,
            population_type=population_type,
            policy_id=policy_id,
        )
        .simulation
    )


def create_report(service, simulation_id, *, year="2025"):
    return service.create_or_reuse_report_output(
        "us", simulation_id, year=year
    ).view.report_output


def test_creates_mapped_report_with_spec_and_initial_run(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)

    creation = service.create_or_reuse_report_output(
        country_id="us",
        simulation_1_id=simulation.id,
        year="2025",
    )
    report = creation.view.report_output

    assert creation.created is True
    assert isinstance(report, ReportOutput)
    assert report.report_kind == "household_single"
    assert isinstance(report.report_spec_json, dict)
    assert isinstance(creation.view.display_run, ReportOutputRun)
    assert creation.view.display_run.status == "pending"
    assert (
        creation.view.display_run.report_spec_snapshot_json == report.report_spec_json
    )


def test_create_reuses_current_report_and_repairs_dual_state(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)
    with orm_session_factory.begin() as session:
        existing = ReportOutput(
            country_id="us",
            simulation_1_id=simulation.id,
            simulation_2_id=None,
            api_version=get_report_output_cache_version("us"),
            status="pending",
            year="2025",
        )
        session.add(existing)
        session.flush()
        report_id = existing.id

    result = service.create_or_reuse_report_output("us", simulation.id, year="2025")

    assert result.created is False
    assert result.view.report_output.id == report_id
    assert result.view.report_output.active_run_id is not None
    assert result.view.report_output.report_spec_json is not None


@pytest.mark.parametrize("missing_secondary", [False, True])
def test_create_rejects_missing_linked_simulation(
    service,
    orm_session_factory,
    missing_secondary,
):
    simulation = create_simulation(orm_session_factory) if missing_secondary else None

    with pytest.raises(ValueError, match="references missing simulation"):
        service.create_or_reuse_report_output(
            "us",
            simulation.id if simulation else 999,
            999 if missing_secondary else None,
        )

    with orm_session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ReportOutput)) == 0


def test_create_ignores_stale_cache_version(service, orm_session_factory):
    simulation = create_simulation(orm_session_factory)
    with orm_session_factory.begin() as session:
        stale = ReportOutput(
            country_id="us",
            simulation_1_id=simulation.id,
            simulation_2_id=None,
            api_version="stale",
            status="pending",
            year="2025",
        )
        session.add(stale)
        session.flush()
        stale_id = stale.id

    current = service.create_or_reuse_report_output("us", simulation.id, year="2025")

    assert current.created is True
    assert current.view.report_output.id != stale_id
    assert current.view.report_output.api_version == get_report_output_cache_version(
        "us"
    )


def test_resolve_is_scoped_to_country_and_validates_id(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)

    assert service.resolve_report_output("us", report.id).report_output.id == report.id
    assert service.resolve_report_output("uk", report.id) is None
    with pytest.raises(Exception, match="Invalid report output ID"):
        service.resolve_report_output("us", -1)


def test_update_complete_stores_python_json_and_promotes_run(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)
    active_run_id = report.active_run_id

    view = service.update_report_output(
        "us",
        report.id,
        status="complete",
        output={"ok": True},
    ).view

    assert view.report_output.output == {"ok": True}
    assert view.report_output.active_run_id is None
    assert view.report_output.latest_successful_run_id == active_run_id
    assert view.display_run.status == "complete"
    assert view.display_run.output == {"ok": True}
    assert view.display_run.started_at is not None
    assert view.display_run.finished_at is not None


def test_update_accepts_existing_v1_json_string_boundary(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)

    view = service.update_report_output("us", report.id, output='{"ok": true}').view

    assert view.report_output.output == {"ok": True}


def test_update_complete_persists_only_compact_society_wide_spm_output(
    service,
    orm_session_factory,
):
    baseline = create_simulation(
        orm_session_factory,
        policy_id=1,
        population_id="us",
        population_type="geography",
    )
    reform = create_simulation(
        orm_session_factory,
        policy_id=2,
        population_id="us",
        population_type="geography",
    )
    report = service.create_or_reuse_report_output(
        "us", baseline.id, reform.id, "2025"
    ).view.report_output

    view = complete_economy_report(
        service, "us", report.id, compact_economy_output()
    ).view

    assert view.report_output.output == compact_economy_output()
    assert view.display_run.output == compact_economy_output()


@pytest.mark.parametrize(
    ("output", "error"),
    [
        ({"budgetary_impact": 42}, "requires SPM provenance"),
        (
            {"budgetary_impact": 42, "spm_config": SPM_CONFIG},
            "legacy spm_config",
        ),
        (
            {**compact_economy_output(), "spm_config": SPM_CONFIG},
            "legacy spm_config",
        ),
    ],
    ids=["absent", "config-only", "dual-field"],
)
def test_update_complete_requires_only_compact_society_wide_spm_provenance(
    service,
    orm_session_factory,
    output,
    error,
):
    baseline = create_simulation(
        orm_session_factory,
        policy_id=1,
        population_id="us",
        population_type="geography",
    )
    reform = create_simulation(
        orm_session_factory,
        policy_id=2,
        population_id="us",
        population_type="geography",
    )
    report = service.create_or_reuse_report_output(
        "us", baseline.id, reform.id, "2025"
    ).view.report_output

    with pytest.raises(ValueError, match=error):
        complete_economy_report(service, "us", report.id, output)

    with orm_session_factory() as session:
        stored = session.get(ReportOutput, report.id)
        assert stored.status == "pending"
        assert stored.output is None


@pytest.mark.parametrize(
    ("country_id", "population_type"),
    [("us", "household"), ("uk", "geography")],
    ids=["us-household", "non-us-economy"],
)
def test_update_complete_preserves_optional_spm_for_other_report_kinds(
    service,
    orm_session_factory,
    country_id,
    population_type,
):
    simulation = create_simulation(
        orm_session_factory,
        country_id=country_id,
        population_id="household-1" if population_type == "household" else country_id,
        population_type=population_type,
    )
    report = service.create_or_reuse_report_output(
        country_id, simulation.id, year="2025"
    ).view.report_output

    service._finished_impacts.result = {"ok": True}
    view = service.update_report_output(
        country_id,
        report.id,
        status="complete",
        output={"ok": True},
    ).view

    assert view.report_output.output == {"ok": True}


def test_update_complete_rejects_legacy_society_wide_spm_output(
    service,
    orm_session_factory,
):
    baseline = create_simulation(
        orm_session_factory,
        policy_id=1,
        population_id="us",
        population_type="geography",
    )
    reform = create_simulation(
        orm_session_factory,
        policy_id=2,
        population_id="us",
        population_type="geography",
    )
    report = service.create_or_reuse_report_output(
        "us", baseline.id, reform.id, "2025"
    ).view.report_output
    legacy = compact_economy_output()
    legacy["spm_provenance"] = {
        "baseline": [SPM_RECEIPT],
        "reform": [SPM_RECEIPT],
    }

    with pytest.raises(ValueError, match="SPM"):
        complete_economy_report(service, "us", report.id, legacy)

    with orm_session_factory() as session:
        stored = session.get(ReportOutput, report.id)
        assert stored.status == "pending"
        assert stored.output is None
        run = session.get(ReportOutputRun, stored.active_run_id)
        assert run.status == "pending"
        assert run.output is None


def test_resolve_legacy_spm_report_returns_new_empty_cache_record(
    service,
    orm_session_factory,
    monkeypatch,
):
    baseline = create_simulation(
        orm_session_factory,
        policy_id=1,
        population_id="us",
        population_type="geography",
    )
    reform = create_simulation(
        orm_session_factory,
        policy_id=2,
        population_id="us",
        population_type="geography",
    )
    legacy_id = insert_outdated_report_output(
        orm_session_factory,
        monkeypatch,
        country_id="us",
        simulation_1_id=baseline.id,
        simulation_2_id=reform.id,
        year="2025",
        output={
            "spm_config": SPM_CONFIG,
            "spm_provenance": {
                "baseline": [SPM_RECEIPT],
                "reform": [SPM_RECEIPT],
            },
        },
    )

    view = service.resolve_report_output("us", legacy_id)

    assert view.response_id == legacy_id
    assert view.report_output.id != legacy_id
    assert view.report_output.api_version == get_report_output_cache_version("us")
    assert view.report_output.status == "pending"
    assert view.report_output.output is None


def test_update_running_requires_mutable_run(service, orm_session_factory):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)
    service.update_report_output("us", report.id, status="error", error_message="No")

    with pytest.raises(ValueError, match="without an active pending or running"):
        service.update_report_output("us", report.id, status="running")


def _add_rerun(orm_session_factory, report_id):
    with orm_session_factory.begin() as session:
        report = session.get(ReportOutput, report_id)
        successful_run_id = report.latest_successful_run_id
        rerun = run_service.create_report_output_run(
            session, report.id, NewReportOutputRun(trigger_type="rerun")
        )
        report.active_run_id = rerun.id
        return rerun.id, successful_run_id


def test_update_running_targets_active_rerun(service, orm_session_factory):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)
    service.update_report_output(
        "us", report.id, status="complete", output={"old": True}
    )
    rerun_id, successful_run_id = _add_rerun(orm_session_factory, report.id)

    view = service.update_report_output("us", report.id, status="running").view

    assert view.display_run.id == rerun_id
    assert view.display_run.status == "running"
    assert view.display_run.started_at is not None
    assert view.report_output.active_run_id == rerun_id
    assert view.report_output.latest_successful_run_id == successful_run_id


def test_failed_rerun_preserves_latest_successful_pointer(
    service,
    orm_session_factory,
):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)
    service.update_report_output(
        "us", report.id, status="complete", output={"old": True}
    )
    rerun_id, successful_run_id = _add_rerun(orm_session_factory, report.id)

    view = service.update_report_output(
        "us", report.id, status="error", error_message="failed"
    ).view

    assert view.report_output.active_run_id is None
    assert view.report_output.latest_successful_run_id == successful_run_id
    assert view.display_run.id == rerun_id
    assert view.display_run.status == "error"
    assert view.display_run.finished_at is not None


def test_noop_and_missing_updates(service, orm_session_factory):
    simulation = create_simulation(orm_session_factory)
    report = create_report(service, simulation.id)

    assert service.update_report_output("us", report.id) is None
    with pytest.raises(LookupError, match="Report output #999 not found"):
        service.update_report_output("us", 999, status="pending")


def create_outdated_economy_report(
    orm_session_factory, monkeypatch, country_id="uk", year="2027"
) -> int:
    """Save a nationwide economy report under an outdated cache version."""
    baseline, reform = (
        create_simulation(
            orm_session_factory,
            country_id=country_id,
            policy_id=policy_id,
            population_id=country_id,
            population_type="geography",
        )
        for policy_id in (1, 2)
    )
    return insert_outdated_report_output(
        orm_session_factory,
        monkeypatch,
        country_id=country_id,
        simulation_1_id=baseline.id,
        simulation_2_id=reform.id,
        year=year,
        output={"outdated": True},
    )


def test_update_with_outdated_id_completes_the_served_current_report(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)
    served = service.resolve_report_output("uk", outdated_id)
    current_id = served.report_output.id

    view = complete_economy_report(service, "uk", outdated_id, {"current": True}).view

    assert view.response_id == outdated_id
    assert view.report_output.id == current_id
    assert view.report_output.status == "complete"
    reopened = service.resolve_report_output("uk", outdated_id)
    assert reopened.report_output.id == current_id
    assert reopened.report_output.status == "complete"
    assert reopened.report_output.output == {"current": True}
    assert reopened.report_output.active_run_id is None
    assert reopened.report_output.latest_successful_run_id is not None
    with orm_session_factory() as session:
        outdated = session.get(ReportOutput, outdated_id)
        assert outdated.output == {"outdated": True}


def test_update_with_outdated_id_creates_the_current_report_when_none_was_served(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)

    view = complete_economy_report(service, "uk", outdated_id, {"current": True}).view

    assert view.response_id == outdated_id
    assert view.report_output.id != outdated_id
    assert view.report_output.api_version == get_report_output_cache_version("uk")
    assert service.resolve_report_output("uk", outdated_id).report_output.output == {
        "current": True
    }


def test_update_with_outdated_id_records_an_error_on_the_served_current_report(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)
    current_id = service.resolve_report_output("uk", outdated_id).report_output.id

    view = service.update_report_output(
        "uk", outdated_id, status="error", error_message="The run failed"
    ).view

    assert view.response_id == outdated_id
    assert view.report_output.id == current_id
    reopened = service.resolve_report_output("uk", outdated_id).report_output
    assert reopened.id == current_id
    assert reopened.status == "error"
    assert reopened.error_message == "The run failed"
    with orm_session_factory() as session:
        outdated = session.get(ReportOutput, outdated_id)
        assert outdated.status == "complete"
        assert outdated.error_message is None


def test_update_with_outdated_id_completes_a_us_economy_report_with_valid_provenance(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(
        orm_session_factory, monkeypatch, country_id="us", year="2025"
    )
    current_id = service.resolve_report_output("us", outdated_id).report_output.id

    view = complete_economy_report(
        service, "us", outdated_id, compact_economy_output()
    ).view

    assert view.response_id == outdated_id
    assert view.report_output.id == current_id
    assert view.report_output.output == compact_economy_output()
    assert view.display_run.output == compact_economy_output()


def stored_rows(orm_session_factory, report_id):
    """Return every stored column of the report and of its runs, oldest first."""

    def columns(row):
        attributes = inspect(row).mapper.column_attrs
        return {column.key: getattr(row, column.key) for column in attributes}

    with orm_session_factory() as session:
        runs = session.scalars(
            select(ReportOutputRun)
            .where(ReportOutputRun.report_output_id == report_id)
            .order_by(ReportOutputRun.run_sequence)
        )
        return columns(session.get(ReportOutput, report_id)), [
            columns(run) for run in runs
        ]


def test_update_with_outdated_id_leaves_a_complete_current_report_as_stored(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)
    first = complete_economy_report(service, "uk", outdated_id, {"first": True})
    current_id = first.view.report_output.id
    # A record written before the run history had its specification.
    with orm_session_factory.begin() as session:
        session.get(ReportOutput, current_id).report_spec_json = None
    before = stored_rows(orm_session_factory, current_id)

    later = complete_economy_report(service, "uk", outdated_id, {"later": True})

    assert (first.changed, later.changed) == (True, False)
    assert later.view.response_id == outdated_id
    assert later.view.report_output.output == {"first": True}
    assert stored_rows(orm_session_factory, current_id) == before


def test_update_with_outdated_id_completes_an_active_rerun(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)
    current_id = complete_economy_report(
        service, "uk", outdated_id, {"old": True}
    ).view.report_output.id
    rerun_id, _successful_run_id = _add_rerun(orm_session_factory, current_id)

    completed = complete_economy_report(service, "uk", outdated_id, {"new": True})

    assert completed.changed
    report, runs = stored_rows(orm_session_factory, current_id)
    assert report["output"] == {"new": True}
    assert (runs[-1]["id"], runs[-1]["output"]) == (rerun_id, {"new": True})
    assert runs[0]["output"] == {"old": True}


def test_update_with_outdated_id_keeps_a_result_stored_after_the_search(
    service,
    orm_session_factory,
    monkeypatch,
):
    """Another request stores the current report's result as this one finds it."""
    outdated_id = create_outdated_economy_report(orm_session_factory, monkeypatch)
    current_id = service.resolve_report_output("uk", outdated_id).report_output.id
    find = service._find_existing_report_output

    def find_then_complete(session, *arguments):
        found = find(session, *arguments)
        session.execute(
            update(ReportOutput)
            .where(ReportOutput.id == current_id)
            .values(status="complete", output={"first": True}, active_run_id=None)
            .execution_options(synchronize_session=False)
        )
        return found

    monkeypatch.setattr(service, "_find_existing_report_output", find_then_complete)
    later = complete_economy_report(service, "uk", outdated_id, {"later": True})

    assert not later.changed
    report, _runs = stored_rows(orm_session_factory, current_id)
    assert report["output"] == {"first": True}


def test_update_with_outdated_id_checks_spm_provenance_on_the_current_report(
    service,
    orm_session_factory,
    monkeypatch,
):
    outdated_id = create_outdated_economy_report(
        orm_session_factory, monkeypatch, country_id="us", year="2025"
    )
    current_id = service.resolve_report_output("us", outdated_id).report_output.id

    with pytest.raises(ValueError, match="requires SPM provenance"):
        complete_economy_report(service, "us", outdated_id, {"budgetary_impact": 42})

    with orm_session_factory() as session:
        current = session.get(ReportOutput, current_id)
        assert current.status == "pending"
        assert current.output is None

import inspect

import pytest
from sqlalchemy import func, select

from policyengine_api.data.v1_models import Simulation, SimulationRun
from policyengine_api.services.simulation_service import (
    SimulationCreateResult,
    SimulationService,
)
from tests.fixtures.database_sessions import recorded_statements


@pytest.fixture
def service(orm_session_factory):
    return SimulationService(orm_session_factory)


def test_public_simulation_methods_do_not_accept_sessions():
    for method_name in (
        "get_or_create_simulation",
        "get_simulation",
        "update_simulation",
    ):
        parameters = inspect.signature(
            getattr(SimulationService, method_name)
        ).parameters
        assert "session" not in parameters
        assert "session_factory" not in parameters


def test_get_or_create_builds_simulation_spec_and_initial_run(service):
    result = service.get_or_create_simulation(
        country_id="us",
        population_id="household-1",
        population_type="household",
        policy_id=1,
    )

    assert isinstance(result, SimulationCreateResult)
    assert result.created is True
    assert isinstance(result.simulation, Simulation)
    assert result.simulation.simulation_spec_json == {
        "country_id": "us",
        "population_id": "household-1",
        "population_type": "household",
        "policy_id": 1,
    }
    assert result.simulation.simulation_spec_schema_version == 1
    assert result.simulation.active_run_id is not None


def test_get_or_create_reuses_existing_row_and_repairs_dual_write_state(
    service,
    orm_session_factory,
):
    with orm_session_factory.begin() as session:
        existing = Simulation(
            country_id="us",
            api_version="old-version",
            population_id="household-1",
            population_type="household",
            policy_id=7,
            status="pending",
        )
        session.add(existing)
        session.flush()
        simulation_id = existing.id

    result = service.get_or_create_simulation(
        country_id="us",
        population_id="household-1",
        population_type="household",
        policy_id=7,
    )

    assert result.created is False
    assert result.simulation.id == simulation_id
    with orm_session_factory() as session:
        stored = session.get(Simulation, simulation_id)
        run = session.get(SimulationRun, stored.active_run_id)
        assert isinstance(run, SimulationRun)
        assert run.simulation_id == simulation_id


def test_get_or_create_rolls_back_simulation_when_dual_write_fails(
    service,
    orm_session_factory,
    monkeypatch,
):
    def fail_dual_write(*_args, **_kwargs):
        msg = "dual write sync failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(service, "ensure_simulation_dual_write_state", fail_dual_write)

    with pytest.raises(RuntimeError, match="dual write sync failed"):
        service.get_or_create_simulation(
            country_id="us",
            population_id="rollback",
            population_type="household",
            policy_id=8,
        )

    with orm_session_factory() as session:
        count = session.scalar(
            select(func.count())
            .select_from(Simulation)
            .where(Simulation.population_id == "rollback")
        )
    assert count == 0


def test_get_simulation_returns_model_scoped_to_country(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    assert service.get_simulation("us", simulation.id).id == simulation.id
    assert service.get_simulation("uk", simulation.id) is None


@pytest.mark.parametrize("simulation_id", [-1, "1", None])
def test_get_simulation_rejects_invalid_ids(service, simulation_id):
    with pytest.raises(Exception, match="Invalid simulation ID"):
        service.get_simulation("us", simulation_id)


def test_update_simulation_updates_model_and_run_with_python_json(
    service,
    orm_session_factory,
):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    updated = service.update_simulation(
        "us",
        simulation.id,
        status="complete",
        output={"result": 42},
    ).simulation

    assert isinstance(updated, Simulation)
    assert updated.output == {"result": 42}
    assert updated.active_run_id is None
    with orm_session_factory() as session:
        run = session.get(SimulationRun, updated.latest_successful_run_id)
        assert run.output == {"result": 42}
        assert run.status == "complete"


def test_update_simulation_accepts_legacy_json_text_at_wire_boundary(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    updated = service.update_simulation(
        "us",
        simulation.id,
        output='{"result": 42}',
    ).simulation

    assert updated.output == {"result": 42}


def test_update_simulation_rejects_legacy_spm_config(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    with pytest.raises(ValueError, match="legacy spm_config"):
        service.update_simulation(
            "us",
            simulation.id,
            status="complete",
            output={"spm_config": {"geography_kind": "national"}},
        )


def test_update_simulation_rejects_incomplete_spm_provenance(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    with pytest.raises(ValueError, match="Field required"):
        service.update_simulation(
            "us",
            simulation.id,
            status="complete",
            output={"spm_provenance": {"geography_kind": "national"}},
        )


def test_update_simulation_persists_only_compact_spm_provenance(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation
    provenance = {
        "schema_version": "canonical-spm-provenance-v2",
        "forecast_id": "spm-rolling-2026-09-09",
        "forecast_sha256": "a" * 64,
        "scenario": "ce_trend",
        "geography_kind": "national",
        "geography_id": None,
        "county_vintage": "2020",
        "as_of": None,
        "years": ["2026"],
        "runtime_versions": {
            "policyengine": "6.2.1",
            "policyengine-core": "3.32.10",
            "policyengine-us": "2.2.1",
            "spm-calculator": "1.0.0",
        },
    }

    updated = service.update_simulation(
        "us",
        simulation.id,
        status="complete",
        output={"result": 42, "spm_provenance": provenance},
    ).simulation

    assert updated.output == {
        "result": 42,
        "spm_provenance": provenance,
    }


def test_get_or_create_marks_previous_spm_output_for_recalculation(
    service,
    orm_session_factory,
):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation
    with orm_session_factory.begin() as session:
        stored = session.get(Simulation, simulation.id)
        stored.status = "complete"
        stored.output = {
            "result": 42,
            "spm_config": {"geography_kind": "national"},
            "spm_provenance": {
                "years": {"2026": {"large": "diagnostics"}},
            },
        }

    refreshed = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    assert refreshed.status == "pending"
    assert refreshed.output is None


def test_update_simulation_replaces_a_complete_result_with_an_old_receipt(
    service,
    orm_session_factory,
):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation
    with orm_session_factory.begin() as session:
        stored = session.get(Simulation, simulation.id)
        stored.status = "complete"
        stored.output = {"spm_config": {"geography_kind": "national"}}
        stored.active_run_id = None

    updated = service.update_simulation(
        "us", simulation.id, status="complete", output={"result": 42}
    )

    assert updated.changed
    assert updated.simulation.output == {"result": 42}


def test_update_simulation_without_values_is_a_noop(service):
    simulation = service.get_or_create_simulation(
        "us", "household-1", "household", 1
    ).simulation

    assert service.update_simulation("us", simulation.id) is None


def test_update_missing_simulation_raises(service):
    with pytest.raises(LookupError, match="Simulation #999 not found"):
        service.update_simulation("us", 999, status="complete")


@pytest.mark.parametrize("population_id", ["1", "00001", 1, "household-1"])
def test_creating_a_simulation_never_locks_a_household_row(
    service, orm_session_factory, population_id
):
    """A numeric household id must not take a locking read of the household table.

    Households are immutable, so the lock served no mutation; a locking read of
    an id that does not exist yet takes an InnoDB gap lock that briefly blocks
    unrelated household inserts into that range. What serializes a repeated
    create is the locking read of `simulations` itself, which is still taken.
    """
    with recorded_statements(orm_session_factory) as sent_statements:
        result = service.get_or_create_simulation(
            country_id="us",
            population_id=population_id,
            population_type="household",
            policy_id=1,
        )
    statements = [" ".join(statement.split()).lower() for statement in sent_statements]

    assert result.created is True
    selects = [item for item in statements if item.startswith("select")]
    assert not any("from household" in item for item in selects), selects
    assert any("from simulations" in item for item in selects), selects

import pytest

from policyengine_api import migration_flags
from policyengine_api.migration_flags import (
    get_migration_context,
    infer_route_group,
)
from policyengine_api.migration_registry import ROUTE_GROUP_CONFIG_BY_NAME


def test_stage6_route_implementation_values_are_typed():
    assert migration_flags.RouteImplementation.FLASK_FALLBACK.value == (
        "flask_fallback"
    )
    assert migration_flags.RouteImplementation.FASTAPI_NATIVE.value == "fastapi_native"


def test_stage6_route_settings_default_to_flask_fallback(monkeypatch):
    for name in (
        "ROUTE_IMPL_HEALTH",
        "ROUTE_IMPL_SPECIFICATION",
        "ROUTE_IMPL_METADATA",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = migration_flags.RouteImplementationSettings.from_environment()

    assert settings == migration_flags.RouteImplementationSettings(
        health=migration_flags.RouteImplementation.FLASK_FALLBACK,
        specification=migration_flags.RouteImplementation.FLASK_FALLBACK,
        metadata=migration_flags.RouteImplementation.FLASK_FALLBACK,
    )


def test_stage6_route_settings_are_independent(monkeypatch):
    monkeypatch.setenv("ROUTE_IMPL_HEALTH", "fastapi_native")
    monkeypatch.setenv("ROUTE_IMPL_SPECIFICATION", "flask_fallback")
    monkeypatch.setenv("ROUTE_IMPL_METADATA", "fastapi_native")

    settings = migration_flags.RouteImplementationSettings.from_environment()

    assert settings.health is migration_flags.RouteImplementation.FASTAPI_NATIVE
    assert settings.specification is migration_flags.RouteImplementation.FLASK_FALLBACK
    assert settings.metadata is migration_flags.RouteImplementation.FASTAPI_NATIVE


def test_stage6_route_settings_reject_invalid_values(monkeypatch):
    monkeypatch.setenv("ROUTE_IMPL_SPECIFICATION", "maybe")

    with pytest.raises(
        ValueError,
        match=(
            "ROUTE_IMPL_SPECIFICATION='maybe' is invalid; expected one of: "
            "fastapi_native, flask_fallback"
        ),
    ):
        migration_flags.RouteImplementationSettings.from_environment()


def test_stage6_route_groups_are_declared_in_migration_registry():
    assert {"health", "specification", "metadata"} <= set(ROUTE_GROUP_CONFIG_BY_NAME)


def test_default_migration_context_preserves_current_behavior(monkeypatch):
    for key in (
        "ROUTE_IMPL_POLICY",
        "DB_WRITE_POLICY",
        "DB_READ_POLICY",
        "SIM_ENTRYPOINT",
    ):
        monkeypatch.delenv(key, raising=False)

    context = get_migration_context("policy")

    assert context.route_impl == "flask_fallback"
    assert context.db_entity == "policy"
    assert context.db_write == "cloud_sql"
    assert context.db_read == "cloud_sql"
    assert context.sim_entrypoint == "old_gateway_direct"
    assert context.sim_compute is None


def test_explicit_valid_migration_context_values(monkeypatch):
    monkeypatch.setenv("ROUTE_IMPL_ECONOMY", "fastapi_native")
    monkeypatch.setenv("DB_WRITE_SIMULATION", "dual_write")
    monkeypatch.setenv("DB_READ_SIMULATION", "read_compare")
    monkeypatch.setenv("SIM_ENTRYPOINT", "cloud_run_simulation_entrypoint")
    monkeypatch.setenv("SIM_COMPUTE_ECONOMY", "v2_shadow")

    context = get_migration_context("economy")

    assert context.route_impl == "fastapi_native"
    assert context.db_entity == "simulation"
    assert context.db_write == "dual_write"
    assert context.db_read == "read_compare"
    assert context.sim_entrypoint == "cloud_run_simulation_entrypoint"
    assert context.sim_compute == "v2_shadow"


def test_invalid_migration_flag_raises(monkeypatch):
    monkeypatch.setenv("DB_READ_POLICY", "spreadsheets")

    with pytest.raises(ValueError, match="DB_READ_POLICY"):
        get_migration_context("policy")


def test_phase10_v1_policy_sources_allow_only_cloud_sql_reads_and_mirroring(
    monkeypatch,
):
    monkeypatch.setenv("DB_WRITE_POLICY", "dual_write")
    monkeypatch.setenv("DB_READ_POLICY", "cloud_sql")

    assert migration_flags.get_v1_policy_write_source() == "dual_write"
    assert migration_flags.get_v1_policy_read_source() == "cloud_sql"

    monkeypatch.setenv("DB_WRITE_POLICY", "supabase")
    with pytest.raises(ValueError, match="DB_WRITE_POLICY"):
        migration_flags.get_v1_policy_write_source()

    monkeypatch.setenv("DB_WRITE_POLICY", "cloud_sql")
    monkeypatch.setenv("DB_READ_POLICY", "read_compare")
    with pytest.raises(ValueError, match="DB_READ_POLICY"):
        migration_flags.get_v1_policy_read_source()


def test_phase11_v1_household_sources_allow_only_cloud_sql_reads_and_dual_write(
    monkeypatch,
):
    monkeypatch.setenv("DB_WRITE_HOUSEHOLD", "dual_write")
    monkeypatch.setenv("DB_READ_HOUSEHOLD", "cloud_sql")

    assert migration_flags.get_v1_household_write_source() == "dual_write"
    assert migration_flags.get_v1_household_read_source() == "cloud_sql"

    monkeypatch.setenv("DB_WRITE_HOUSEHOLD", "supabase")
    with pytest.raises(ValueError, match="DB_WRITE_HOUSEHOLD"):
        migration_flags.get_v1_household_write_source()

    monkeypatch.setenv("DB_WRITE_HOUSEHOLD", "cloud_sql")
    monkeypatch.setenv("DB_READ_HOUSEHOLD", "read_compare")
    with pytest.raises(ValueError, match="DB_READ_HOUSEHOLD"):
        migration_flags.get_v1_household_read_source()


@pytest.mark.parametrize(
    "explicit_sources",
    [
        {"db_write_source": "invalid", "db_read_source": None},
        {"db_write_source": None, "db_read_source": "invalid"},
    ],
)
def test_explicit_migration_context_rejects_invalid_database_sources(
    explicit_sources,
):
    with pytest.raises(ValueError, match="invalid explicit database"):
        get_migration_context(
            "metadata",
            explicit_db_sources=migration_flags.ExplicitDatabaseSources(
                **explicit_sources
            ),
        )


@pytest.mark.parametrize(
    ("path", "expected_group"),
    [
        ("/", "home"),
        ("/health", "health"),
        ("/simulation-gateway-check", "health"),
        ("/readiness-check", "health"),
        ("/v2/openapi.json", "specification"),
        ("/us/metadata", "metadata"),
        ("/v2/variables", "metadata"),
        ("/v2/parameters/children", "metadata"),
        ("/v2/dynamic-parameters", "metadata"),
        ("/v2/dynamic-parameters/children", "metadata"),
        ("/v2/dynamic-parameter-values", "metadata"),
        (
            "/v2/dynamic-parameter-values/00000000-0000-0000-0000-000000000001",
            "metadata",
        ),
        ("/v2/model-catalog/dynamic-parameters", "metadata"),
        ("/v2/regions/state%2Fca", "metadata"),
        ("/v2/policies", "policy"),
        ("/v2/policies/00000000-0000-0000-0000-000000000001", "policy"),
        ("/v2/user-policies", "policy"),
        (
            "/v2/user-policies/00000000-0000-0000-0000-000000000001",
            "policy",
        ),
        ("/v2/user-dynamics", "policy"),
        (
            "/v2/user-dynamics/00000000-0000-0000-0000-000000000001",
            "policy",
        ),
        ("/v2/user-households", "household"),
        ("/v2/household-calculations", "household"),
        (
            "/v2/household-calculations/00000000-0000-0000-0000-000000000001",
            "household",
        ),
        ("/v2/user-simulations", "simulation"),
        ("/v2/user-reports/00000000-0000-0000-0000-000000000001", "report"),
        (
            "/v2/household-run-calculations/00000000-0000-0000-0000-000000000001",
            "report",
        ),
        ("/v2/me", "user_profile"),
        ("/v2/me/upgrade", "user_profile"),
        ("/us/policy/1", "policy"),
        ("/us/policies", "policy"),
        ("/us/household/1", "household"),
        ("/us/calculate", "household"),
        ("/us/economy/1/over/2", "economy"),
        ("/us/economy/1/over/2/budget-window", "economy"),
        ("/us/simulation/1", "simulation"),
        ("/simulations", "simulation"),
        ("/us/report/1", "report"),
    ],
)
def test_infer_route_group(path, expected_group):
    assert infer_route_group(path) == expected_group

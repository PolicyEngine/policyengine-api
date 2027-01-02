"""The one-time migration of saved records' API v1 references (D4 · 1).

Saved reforms, households, reports and simulations, dry runs, running again,
the kind filter and the sample comparison. The rows, the stand-in for the
simulation service and the helpers are in ``saved_record_migration_support``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from policyengine_api.data.v2.models import (
    UserDynamic,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserSimulationAssociation,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportDefinition,
    ApiV2ReportKind,
    FailureReason,
    PolicySide,
    RowOutcome,
    SavedRecordKind,
)
from tests.fixtures.economy_results import us_economy_result
from tests.integration.saved_record_migration_support import (
    CTC_AMOUNT,
    CTC_REFORM,
    CTC_REFORM_WITH_ELASTICITY,
    CTC_REFORM_WITH_REMOVED_PARAMETER,
    ECONOMY_REPORT,
    EITC_RATE,
    HOUSEHOLD_REPORT,
    INCOME_ELASTICITY,
    MISSING_PARAMETER_REPORT,
    ONLY_REMOVED_PARAMETER,
    REMOVED_PARAMETER,
    RUN_VERSIONS,
    SAVED_SIMULATION,
    UNKNOWN_REGION_REPORT,
    V1_HOUSEHOLD,
    ApiV2Rows,
    dynamic_values,
    migrate,
    migration_service,
    policy_mapping,
    policy_values,
    read_only_runtime_role_sessions,
    remaining_of,
    result_of,
    row_counts,
    runtime_role_sessions,
    save_row,
    simulation_service_for,
    store_v1_result,
    stored_row,
    stored_rows_in,
)
from tests.integration.stored_report_rows import (
    RunSettings,
    store_report,
    store_report_run,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles


@pytest.fixture
def runtime_sessions(
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
    managed_v2_roles: ManagedV2Roles,
) -> sessionmaker[Session]:
    return runtime_role_sessions(v2_sessions_as_role, managed_v2_roles)


@pytest.fixture
def stored_rows(
    v1_sessions: sessionmaker[OrmSession],
    v2_owner_sessions: sessionmaker[Session],
) -> Iterator[ApiV2Rows]:
    yield from stored_rows_in(v1_sessions, v2_owner_sessions)


@pytest.fixture
def read_only_runtime_sessions(
    disposable_v2_database_url: str, managed_v2_roles: ManagedV2Roles
) -> Iterator[sessionmaker[Session]]:
    yield from read_only_runtime_role_sessions(
        disposable_v2_database_url, managed_v2_roles
    )


# Saved reforms.


def test_a_saved_reform_is_pointed_at_its_v1_policy_s_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
        name="Bigger CTC",
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows)

    mapping = policy_mapping(v2_owner_sessions, CTC_REFORM)
    assert mapping is not None
    assert mapping.dynamic_id is None
    row = stored_row(v2_owner_sessions, UserPolicy, saved)
    assert (row.policy_id, row.legacy_policy_id) == (mapping.policy_id, CTC_REFORM)
    result = result_of(run, saved)
    assert result.outcome is RowOutcome.MIGRATED
    assert result.api_v2_id == mapping.policy_id
    assert result.saved_dynamic_id is None
    assert policy_values(v2_owner_sessions, mapping.policy_id) == {(CTC_AMOUNT, 3000)}
    assert run.closing_check.passed


def test_model_assumptions_become_a_dynamic_and_a_saved_dynamic_with_its_name(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_ELASTICITY,
        name="CTC with responses",
        description="With labour supply responses",
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows)

    mapping = policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_ELASTICITY)
    assert mapping is not None
    assert mapping.dynamic_id is not None
    assert policy_values(v2_owner_sessions, mapping.policy_id) == {(CTC_AMOUNT, 3500)}
    assert dynamic_values(v2_owner_sessions, mapping.dynamic_id) == {
        (INCOME_ELASTICITY, 0.1)
    }
    result = result_of(run, saved)
    assert result.saved_dynamic_id is not None
    saved_dynamic = stored_row(v2_owner_sessions, UserDynamic, result.saved_dynamic_id)
    assert (
        saved_dynamic.user_id,
        saved_dynamic.country_id,
        saved_dynamic.dynamic_id,
        saved_dynamic.name,
        saved_dynamic.description,
    ) == (
        stored_rows.first_user,
        "us",
        mapping.dynamic_id,
        "CTC with responses",
        "With labour supply responses",
    )
    assert (
        stored_row(v2_owner_sessions, UserPolicy, saved).policy_id == mapping.policy_id
    )


def test_a_saved_reform_with_a_missing_parameter_is_left_and_listed(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_REMOVED_PARAMETER,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows)

    result = result_of(run, saved)
    assert result.outcome is RowOutcome.MISSING_PARAMETERS
    assert result.missing_parameters == (REMOVED_PARAMETER,)
    assert stored_row(v2_owner_sessions, UserPolicy, saved).policy_id is None
    assert policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    assert remaining_of(run, SavedRecordKind.SAVED_REFORM).missing_parameters == 1
    assert run.closing_check.passed


def test_the_second_mode_keeps_the_parameters_that_still_exist(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    partly_missing = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_REMOVED_PARAMETER,
    )
    wholly_missing = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=ONLY_REMOVED_PARAMETER,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows, drop_missing_parameters=True)

    migrated = result_of(run, partly_missing)
    assert migrated.outcome is RowOutcome.MIGRATED
    assert migrated.dropped_parameters == (REMOVED_PARAMETER,)
    assert migrated.api_v2_id is not None
    assert policy_values(v2_owner_sessions, migrated.api_v2_id) == {(EITC_RATE, 0.4)}
    row = stored_row(v2_owner_sessions, UserPolicy, partly_missing)
    assert row.policy_id == migrated.api_v2_id
    # The kept policy isn't the API v1 policy's copy, so the API v1 ID gets no mapping.
    assert policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    left = result_of(run, wholly_missing)
    assert left.outcome is RowOutcome.EVERY_PARAMETER_MISSING
    assert left.missing_parameters == (REMOVED_PARAMETER,)
    assert stored_row(v2_owner_sessions, UserPolicy, wholly_missing).policy_id is None
    assert remaining_of(run, SavedRecordKind.SAVED_REFORM).every_parameter_missing == 1
    assert run.closing_check.passed


# Saved households and saved simulations.


def test_a_saved_household_is_listed_and_not_migrated(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserHouseholdAssociation,
        user_id=stored_rows.first_user,
        legacy_household_id=V1_HOUSEHOLD,
        name="My household",
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )
    before = row_counts(v2_owner_sessions)

    run = migrate(service, stored_rows)

    assert row_counts(v2_owner_sessions) == before
    row = stored_row(v2_owner_sessions, UserHouseholdAssociation, saved)
    assert (row.household_id, row.legacy_household_id) == (None, V1_HOUSEHOLD)
    listed = result_of(run, saved)
    assert (listed.outcome, listed.api_v2_id) == (RowOutcome.NOT_MIGRATED, None)
    assert remaining_of(run, SavedRecordKind.SAVED_HOUSEHOLD).not_migrated == 1
    assert run.closing_check.passed


def test_a_saved_simulation_is_listed_and_not_migrated(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserSimulationAssociation,
        user_id=stored_rows.first_user,
        legacy_simulation_id=SAVED_SIMULATION,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows)

    assert result_of(run, saved).outcome is RowOutcome.NOT_MIGRATED
    assert (
        stored_row(v2_owner_sessions, UserSimulationAssociation, saved).simulation_id
        is None
    )
    assert remaining_of(run, SavedRecordKind.SAVED_SIMULATION).not_migrated == 1
    assert run.closing_check.passed


# Saved reports.


def test_identical_v1_reports_share_one_report_with_each_side_split(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    first = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
        name="CTC report",
    )
    second = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.second_user,
        legacy_report_id=ECONOMY_REPORT,
        name="Same report, another user",
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    mapping = policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_ELASTICITY)
    assert mapping is not None
    assert simulation_service.definitions == [
        ApiV2ReportDefinition(
            country_id="us",
            kind=ApiV2ReportKind.ECONOMY,
            baseline=PolicySide(policy_id=None, dynamic_id=None),
            reform=PolicySide(
                policy_id=mapping.policy_id, dynamic_id=mapping.dynamic_id
            ),
            year=2026,
            region_code="us",
            budget_window_size=None,
            household_id=None,
        )
    ]
    (report_id,) = simulation_service.reports.values()
    for row_id, name in ((first, "CTC report"), (second, "Same report, another user")):
        row = stored_row(v2_owner_sessions, UserReportAssociation, row_id)
        assert (row.report_id, row.legacy_report_id, row.name) == (
            report_id,
            ECONOMY_REPORT,
            name,
        )
        assert result_of(run, row_id).api_v2_id == report_id
    assert run.closing_check.passed


def test_a_saved_budget_window_becomes_a_budget_window_report(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
        budget_window_years=10,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    (definition,) = simulation_service.definitions
    assert definition.kind is ApiV2ReportKind.BUDGET_WINDOW
    assert (definition.year, definition.budget_window_size) == (2026, 10)
    row = stored_row(v2_owner_sessions, UserReportAssociation, saved)
    assert row.report_id == simulation_service.reports[definition]
    assert row.budget_window_years == 10
    assert result_of(run, saved).outcome is RowOutcome.MIGRATED


def test_a_report_of_one_household_is_listed_and_not_migrated(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=HOUSEHOLD_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)
    before = row_counts(v2_owner_sessions)

    run = migrate(service, stored_rows)

    assert row_counts(v2_owner_sessions) == before
    assert simulation_service.definitions == []
    listed = result_of(run, saved)
    assert (listed.outcome, listed.api_v2_id) == (RowOutcome.NOT_MIGRATED, None)
    row = stored_row(v2_owner_sessions, UserReportAssociation, saved)
    assert (row.report_id, row.legacy_report_id) == (None, HOUSEHOLD_REPORT)
    assert remaining_of(run, SavedRecordKind.SAVED_REPORT).not_migrated == 1
    assert run.closing_check.passed


def test_reports_that_cant_migrate_are_left_with_a_reason(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    missing_parameter = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=MISSING_PARAMETER_REPORT,
    )
    unknown_region = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=UNKNOWN_REGION_REPORT,
    )
    refused = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    no_v1_report = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=940_399,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    simulation_service.refused.add(ApiV2ReportKind.ECONOMY)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    skipped = result_of(run, missing_parameter)
    assert skipped.outcome is RowOutcome.MISSING_PARAMETERS
    assert skipped.missing_parameters == (REMOVED_PARAMETER,)
    assert result_of(run, unknown_region).failure_reason is FailureReason.UNKNOWN_REGION
    assert result_of(run, refused).failure_reason is FailureReason.REPORT_REFUSED
    assert (
        result_of(run, no_v1_report).failure_reason is FailureReason.V1_RECORD_NOT_FOUND
    )
    for row_id in (missing_parameter, unknown_region, refused, no_v1_report):
        assert (
            stored_row(v2_owner_sessions, UserReportAssociation, row_id).report_id
            is None
        )
    remaining = remaining_of(run, SavedRecordKind.SAVED_REPORT)
    assert (remaining.missing_parameters, remaining.failed) == (1, 3)
    assert not run.closing_check.passed
    # Only the refused report reached the simulation service.
    assert [item.kind for item in simulation_service.definitions] == [
        ApiV2ReportKind.ECONOMY
    ]


# Dry runs and running again.


def test_a_dry_run_writes_nothing_and_predicts_the_real_run(
    runtime_sessions,
    v1_sessions,
    v2_owner_sessions,
    stored_rows,
    read_only_runtime_sessions,
) -> None:
    saved_rows = [
        save_row(
            v2_owner_sessions,
            UserPolicy,
            user_id=stored_rows.first_user,
            legacy_policy_id=legacy_policy_id,
        )
        for legacy_policy_id in (CTC_REFORM_WITH_ELASTICITY, ONLY_REMOVED_PARAMETER)
    ]
    saved_rows.append(
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=ECONOMY_REPORT,
        )
    )
    saved_rows.append(
        save_row(
            v2_owner_sessions,
            UserHouseholdAssociation,
            user_id=stored_rows.first_user,
            legacy_household_id=V1_HOUSEHOLD,
        )
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)
    read_only_service = migration_service(
        read_only_runtime_sessions, v1_sessions, simulation_service
    )
    before = row_counts(v2_owner_sessions)

    dry_run = migrate(read_only_service, stored_rows, apply=False)

    assert row_counts(v2_owner_sessions) == before
    assert simulation_service.definitions == []
    assert stored_row(v2_owner_sessions, UserPolicy, saved_rows[0]).policy_id is None
    real_run = migrate(service, stored_rows)
    assert [
        (result.row_id, result.outcome, result.missing_parameters)
        for result in dry_run.results
    ] == [
        (result.row_id, result.outcome, result.missing_parameters)
        for result in real_run.results
    ]
    assert dry_run.closing_check == real_run.closing_check


def test_a_second_run_finds_nothing_left_to_migrate(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)
    migrate(service, stored_rows)

    second = migrate(service, stored_rows)

    assert second.results == ()
    assert second.closing_check.passed
    assert len(simulation_service.definitions) == 1


def test_the_limit_leaves_rows_the_closing_check_counts(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    for legacy_policy_id in (CTC_REFORM, CTC_REFORM_WITH_ELASTICITY):
        save_row(
            v2_owner_sessions,
            UserPolicy,
            user_id=stored_rows.first_user,
            legacy_policy_id=legacy_policy_id,
        )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows, limit=1)

    assert [result.outcome for result in run.results] == [RowOutcome.MIGRATED]
    assert remaining_of(run, SavedRecordKind.SAVED_REFORM).not_attempted == 1
    assert not run.closing_check.passed


def test_a_listed_report_counts_towards_the_limit_in_every_run(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    listed, _later = (
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            created_at=datetime(2026, 1, day, tzinfo=UTC),
        )
        for day, legacy_report_id in ((1, HOUSEHOLD_REPORT), (2, ECONOMY_REPORT))
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    for _run in range(2):
        run = migrate(service, stored_rows, limit=1)

        assert [(result.row_id, result.outcome) for result in run.results] == [
            (listed, RowOutcome.NOT_MIGRATED)
        ]
        remaining = remaining_of(run, SavedRecordKind.SAVED_REPORT)
        assert (remaining.not_migrated, remaining.not_attempted) == (1, 1)
        assert not run.closing_check.passed


def test_a_run_of_some_kinds_leaves_the_others_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_reform = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    saved_report = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(
        service,
        stored_rows,
        kinds=(SavedRecordKind.SAVED_REFORM, SavedRecordKind.SAVED_HOUSEHOLD),
    )

    assert [result.row_id for result in run.results] == [saved_reform]
    assert (
        stored_row(v2_owner_sessions, UserReportAssociation, saved_report).report_id
        is None
    )
    assert simulation_service.definitions == []
    assert [item.kind for item in run.closing_check.remaining] == [
        SavedRecordKind.SAVED_REFORM,
        SavedRecordKind.SAVED_HOUSEHOLD,
    ]
    assert run.closing_check.passed


def test_the_sample_compares_a_migrated_report_s_run_with_v1_s_result(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    catalog = stored_rows.report_catalog
    assert catalog is not None
    with v2_owner_sessions.begin() as session:
        calculated = store_report(session, catalog)
        run_ids = store_report_run(
            session,
            catalog,
            calculated,
            RunSettings(versions=RUN_VERSIONS),
            result=us_economy_result(),
        )
        never_run = store_report(session, catalog)
        failed = store_report(session, catalog)
        store_report_run(
            session,
            catalog,
            failed,
            RunSettings(versions=RUN_VERSIONS, status="failed", error_message="x"),
        )
    for legacy_report_id, report_id in (
        (ECONOMY_REPORT, calculated.report_id),
        (MISSING_PARAMETER_REPORT, never_run.report_id),
        (UNKNOWN_REGION_REPORT, failed.report_id),
    ):
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            report_id=report_id,
        )
    # A saved report holding only its API v2 report wasn't migrated.
    save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.second_user,
        report_id=calculated.report_id,
    )
    store_v1_result(
        v1_sessions,
        ECONOMY_REPORT,
        budgetary_impact=-10.0e9,
        country_package_version="1.420.0",
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    comparison = service.compare_sample(
        size=5,
        country_ids=("us",),
        user_ids=(stored_rows.first_user, stored_rows.second_user),
    )

    expected = us_economy_result()["budget"]["budgetary_impact"]
    (item,) = comparison.comparisons
    assert (item.legacy_report_id, item.report_id, item.report_run_id) == (
        ECONOMY_REPORT,
        calculated.report_id,
        run_ids.report_run_id,
    )
    assert (item.api_v1_budgetary_impact, item.api_v1_country_package_version) == (
        -10.0e9,
        "1.420.0",
    )
    assert item.api_v2_budgetary_impact == pytest.approx(expected)
    assert item.api_v2_country_package_version == "2.2.2"
    assert item.relative_difference == pytest.approx((expected + 10.0e9) / 10.0e9)
    assert simulation_service.definitions == []


def test_the_sample_takes_at_most_its_size(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    catalog = stored_rows.report_catalog
    assert catalog is not None
    for legacy_report_id in (ECONOMY_REPORT, HOUSEHOLD_REPORT):
        with v2_owner_sessions.begin() as session:
            report = store_report(session, catalog)
            store_report_run(
                session,
                catalog,
                report,
                RunSettings(versions=RUN_VERSIONS),
                result=us_economy_result(),
            )
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            report_id=report.report_id,
        )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    comparison = service.compare_sample(
        size=1, country_ids=("us",), user_ids=(stored_rows.first_user,)
    )

    (item,) = comparison.comparisons
    # API v1 stored no result for this report.
    assert item.api_v1_budgetary_impact is None
    assert item.relative_difference is None

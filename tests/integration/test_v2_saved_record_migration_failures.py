"""How the one-time saved-record migration fails, and its second mode (D4 · 1).

Rows that can't migrate fail alone and the run goes on; the second mode on
saved reports; and dry runs that predict real runs. The rows, the stand-in for
the simulation service and the helpers are in ``saved_record_migration_support``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    LegacyPolicyMapping,
    UserDynamic,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
)
from policyengine_api.services.v2.saved_record_migration.database_session import (
    SavedRecordMigrationDatabaseSession,
    V1RecordDatabaseSession,
)
from policyengine_api.services.v2.saved_record_migration.services import (
    V2SavedRecordMigrationService,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportKind,
    FailureReason,
    MigrationRun,
    PolicySide,
    RowOutcome,
)
from tests.fixtures.database_sessions import v2_read_only_role_sessions
from tests.integration.saved_record_migration_support import (
    BASELINE_MISSING_REPORT,
    CTC_REFORM,
    CTC_REFORM_WITH_ELASTICITY,
    CTC_REFORM_WITH_REMOVED_PARAMETER,
    ECONOMY_REPORT,
    EITC_RATE,
    EVERY_PARAMETER_MISSING_REPORT,
    HOUSEHOLD_REPORT,
    MISSING_PARAMETER_REPORT,
    OTHER_REMOVED_PARAMETER,
    REMOVED_PARAMETER,
    RUNNING_VERSION,
    V1_HOUSEHOLD,
    ApiV2Rows,
    migrate,
    migration_service,
    policy_mapping,
    policy_values,
    result_of,
    runtime_role_sessions,
    save_row,
    simulation_service_for,
    stored_row,
    stored_rows_in,
)
from tests.integration.simulation_rows import add_row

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
    """Yield the runtime role's sessions, every transaction READ ONLY."""
    with v2_read_only_role_sessions(
        disposable_v2_database_url, managed_v2_roles.runtime
    ) as sessions:
        yield sessions


# Review round 1.


def test_a_saved_dynamic_that_cant_take_the_description_fails_its_row_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    # A saved dynamic's description takes at most 10,000 characters, while a
    # saved reform's is unbounded.
    too_long = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_ELASTICITY,
        description="x" * 10_001,
    )
    later = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.second_user,
        legacy_policy_id=CTC_REFORM,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    dry_run = migrate(service, stored_rows, apply=False)
    run = migrate(service, stored_rows)

    for checked in (dry_run, run):
        result = result_of(checked, too_long)
        assert (result.outcome, result.failure_reason) == (
            RowOutcome.FAILED,
            FailureReason.SAVED_DYNAMIC_NOT_VALID,
        )
    assert result_of(run, later).outcome is RowOutcome.MIGRATED
    assert stored_row(v2_owner_sessions, UserPolicy, too_long).policy_id is None
    with v2_owner_sessions() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(UserDynamic)
                .where(col(UserDynamic.user_id) == stored_rows.first_user)
            )
            == 0
        )


def test_a_refused_report_is_asked_for_once_for_all_its_saved_reports(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=user_id,
            legacy_report_id=HOUSEHOLD_REPORT,
        )
        for user_id in (stored_rows.first_user, stored_rows.second_user)
    ]
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    simulation_service.refused.add(ApiV2ReportKind.HOUSEHOLD)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    assert len(simulation_service.definitions) == 1
    for row_id in saved_rows:
        assert result_of(run, row_id).failure_reason is FailureReason.REPORT_REFUSED
        assert (
            stored_row(v2_owner_sessions, UserReportAssociation, row_id).report_id
            is None
        )


def test_an_unexpected_error_fails_its_row_and_the_run_goes_on(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    broken = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=HOUSEHOLD_REPORT,
    )
    later = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    simulation_service.broken.add(ApiV2ReportKind.HOUSEHOLD)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    failed = result_of(run, broken)
    assert (failed.outcome, failed.failure_reason) == (
        RowOutcome.FAILED,
        FailureReason.UNEXPECTED_ERROR,
    )
    # Only the error's type and first line are kept, so no row's contents
    # reach the output.
    assert failed.failure_detail == (
        "RuntimeError: the stand-in simulation service broke"
    )
    assert result_of(run, later).outcome is RowOutcome.MIGRATED
    assert not run.closing_check.passed


def test_the_second_mode_drops_missing_parameters_from_both_sides_of_a_report(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    reduced = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=MISSING_PARAMETER_REPORT,
    )
    every_parameter_missing = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=EVERY_PARAMETER_MISSING_REPORT,
    )
    baseline_missing = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=BASELINE_MISSING_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows, drop_missing_parameters=True)

    migrated = result_of(run, reduced)
    assert (migrated.outcome, migrated.dropped_parameters) == (
        RowOutcome.MIGRATED,
        (REMOVED_PARAMETER,),
    )
    left = result_of(run, every_parameter_missing)
    # Both sides' missing parameters are listed.
    assert (left.outcome, left.missing_parameters) == (
        RowOutcome.EVERY_PARAMETER_MISSING,
        (OTHER_REMOVED_PARAMETER, REMOVED_PARAMETER),
    )
    assert (
        stored_row(
            v2_owner_sessions, UserReportAssociation, every_parameter_missing
        ).report_id
        is None
    )
    baseline_result = result_of(run, baseline_missing)
    assert (baseline_result.outcome, baseline_result.dropped_parameters) == (
        RowOutcome.MIGRATED,
        (REMOVED_PARAMETER,),
    )
    reduced_definition, baseline_definition = simulation_service.definitions
    assert reduced_definition.baseline == PolicySide(policy_id=None, dynamic_id=None)
    assert reduced_definition.reform is not None
    assert reduced_definition.reform.policy_id is not None
    assert policy_values(v2_owner_sessions, reduced_definition.reform.policy_id) == {
        (EITC_RATE, 0.4)
    }
    # The kept part isn't a copy of the API v1 policy, so it gets no mapping.
    assert policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_REMOVED_PARAMETER) is None
    ctc_mapping = policy_mapping(v2_owner_sessions, CTC_REFORM)
    assert ctc_mapping is not None
    assert baseline_definition.baseline == PolicySide(policy_id=None, dynamic_id=None)
    assert baseline_definition.reform == PolicySide(
        policy_id=ctc_mapping.policy_id, dynamic_id=None
    )


def test_a_saved_report_changed_while_its_report_is_found_is_left_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)

    def delete_the_saved_report() -> None:
        with v2_owner_sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id) == saved
                )
            )

    simulation_service.while_answering = delete_the_saved_report
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    result = result_of(run, saved)
    assert (result.outcome, result.failure_reason) == (
        RowOutcome.FAILED,
        FailureReason.ROW_CHANGED,
    )


def test_saved_reforms_of_one_api_v1_policy_share_its_copy(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        save_row(
            v2_owner_sessions,
            UserPolicy,
            user_id=user_id,
            legacy_policy_id=CTC_REFORM,
        )
        for user_id in (stored_rows.first_user, stored_rows.second_user)
    ]
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    migrate(service, stored_rows)

    mapping = policy_mapping(v2_owner_sessions, CTC_REFORM)
    assert mapping is not None
    assert {
        stored_row(v2_owner_sessions, UserPolicy, row_id).policy_id
        for row_id in saved_rows
    } == {mapping.policy_id}


def test_a_policy_mapped_from_another_source_fails_in_the_dry_run_too(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    assert stored_rows.report_catalog is not None
    with v2_owner_sessions.begin() as session:
        add_row(
            session,
            LegacyPolicyMapping,
            id=uuid4(),
            country_id="us",
            legacy_policy_id=CTC_REFORM,
            policy_id=stored_rows.report_catalog.policy_id,
            source_policy_hash="another-source-hash",
        )
    saved = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    dry_run = migrate(service, stored_rows, apply=False)
    run = migrate(service, stored_rows)

    for checked in (dry_run, run):
        result = result_of(checked, saved)
        assert (result.outcome, result.failure_reason) == (
            RowOutcome.FAILED,
            FailureReason.POLICY_NOT_COPYABLE,
        )


# Review round 2.


def test_a_run_without_the_simulation_service_writes_nothing_for_a_report(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved = save_row(
        v2_owner_sessions,
        UserReportAssociation,
        user_id=stored_rows.first_user,
        legacy_report_id=ECONOMY_REPORT,
    )
    service = V2SavedRecordMigrationService(
        SavedRecordMigrationDatabaseSession(runtime_sessions),
        V1RecordDatabaseSession(v1_sessions),
        running_policyengine_version=RUNNING_VERSION,
    )

    run = migrate(service, stored_rows)

    assert result_of(run, saved).failure_reason is (
        FailureReason.SIMULATION_SERVICE_UNAVAILABLE
    )
    # Nothing was copied for a report the run couldn't ask for.
    assert policy_mapping(v2_owner_sessions, CTC_REFORM_WITH_ELASTICITY) is None


def test_an_unexpected_error_in_a_saved_household_fails_its_row_alone(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows, monkeypatch
) -> None:
    from policyengine_api.services.v2.households import services as households

    def broken_copy(*_arguments: object) -> None:
        message = "the household copy broke"
        raise RuntimeError(message)

    monkeypatch.setattr(households, "mirror_legacy_household_in_session", broken_copy)
    saved_reform = save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM,
    )
    saved_household = save_row(
        v2_owner_sessions,
        UserHouseholdAssociation,
        user_id=stored_rows.first_user,
        legacy_household_id=V1_HOUSEHOLD,
    )
    service = migration_service(
        runtime_sessions,
        v1_sessions,
        simulation_service_for(v2_owner_sessions, stored_rows),
    )

    run = migrate(service, stored_rows)

    failed = result_of(run, saved_household)
    assert (failed.failure_reason, failed.failure_detail) == (
        FailureReason.UNEXPECTED_ERROR,
        "RuntimeError: the household copy broke",
    )
    assert result_of(run, saved_reform).outcome is RowOutcome.MIGRATED


def test_an_unexpected_report_error_is_met_once_for_all_its_saved_reports(
    runtime_sessions, v1_sessions, v2_owner_sessions, stored_rows
) -> None:
    saved_rows = [
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=user_id,
            legacy_report_id=HOUSEHOLD_REPORT,
        )
        for user_id in (stored_rows.first_user, stored_rows.second_user)
    ]
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    simulation_service.broken.add(ApiV2ReportKind.HOUSEHOLD)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)

    run = migrate(service, stored_rows)

    assert len(simulation_service.definitions) == 1
    for row_id in saved_rows:
        assert result_of(run, row_id).failure_reason is FailureReason.UNEXPECTED_ERROR


def test_a_read_only_dry_run_of_the_second_mode_predicts_the_real_run(
    runtime_sessions,
    v1_sessions,
    v2_owner_sessions,
    stored_rows,
    read_only_runtime_sessions,
) -> None:
    for legacy_report_id, budget_window_years in (
        (HOUSEHOLD_REPORT, None),
        (ECONOMY_REPORT, 10),
        (MISSING_PARAMETER_REPORT, None),
        (EVERY_PARAMETER_MISSING_REPORT, None),
    ):
        save_row(
            v2_owner_sessions,
            UserReportAssociation,
            user_id=stored_rows.first_user,
            legacy_report_id=legacy_report_id,
            budget_window_years=budget_window_years,
        )
    save_row(
        v2_owner_sessions,
        UserPolicy,
        user_id=stored_rows.first_user,
        legacy_policy_id=CTC_REFORM_WITH_REMOVED_PARAMETER,
    )
    simulation_service = simulation_service_for(v2_owner_sessions, stored_rows)
    service = migration_service(runtime_sessions, v1_sessions, simulation_service)
    read_only_service = migration_service(
        read_only_runtime_sessions, v1_sessions, simulation_service
    )

    dry_run = migrate(
        read_only_service, stored_rows, apply=False, drop_missing_parameters=True
    )
    real_run = migrate(service, stored_rows, drop_missing_parameters=True)

    def outcomes(run: MigrationRun) -> list[tuple]:
        return [
            (
                result.row_id,
                result.outcome,
                result.missing_parameters,
                result.dropped_parameters,
                result.notes,
            )
            for result in run.results
        ]

    assert outcomes(dry_run) == outcomes(real_run)
    assert dry_run.closing_check == real_run.closing_check

"""The one-time migration of saved records' API v1 references (D4 · 1).

A run reads the saved reforms, saved households, saved reports and saved
simulations that hold an API v1 reference and no API v2 reference, oldest
first, and gives each of the first three its API v2 record:

- a saved reform its API v1 policy's copy in API v2, found or made by API
  v1's policy copy (``mirror_legacy_policy_in_session``), which splits the
  policy's model assumptions into a dynamic; an API v1 policy with
  assumptions also gives the owner a saved dynamic with the saved reform's
  name and description;
- a saved household its API v1 household's copy
  (``mirror_legacy_household_in_session``);
- a saved report the report the simulation service finds or creates by key
  for the API v1 report's definition, each side's API v1 policy copied and
  split as above. A side left with no policy values names no policy
  (C1 · 35, 9a), so identical API v1 reports end on one report.

Saved simulations are only listed. A row whose policies set a parameter the
running catalog lacks is left on its API v1 reference and listed (A1 · 6),
unless the run drops missing parameters (the second mode, for E1 · 4): then
it migrates from the parameters that still exist, stored without an API v1 ID
mapping, and a row whose every parameter is missing is still left. A row
keeps its API v1 reference too; a row holding both is the record that it was
migrated. A dry run reads both databases, writes nothing and calls no other
service.

Each saved record is written in its own transaction, and a saved report's
copies commit before the simulation service is asked for the report, since
it reads them itself. A row the run can't migrate fails alone, with a
reason, and keeps its API v1 reference. Running again picks up what is left.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import ValidationError

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.catalog.region_references import (
    load_region_references,
)
from policyengine_api.services.v2.saved_record_migration.database_connectors.reads import (  # noqa: E501  # a dotted module path cannot be wrapped
    read_budget_summary_rows,
    read_migrated_economy_report_runs,
    read_saved_households_holding_only_v1_households,
    read_saved_reforms_holding_only_v1_policies,
    read_saved_reports_holding_only_v1_reports,
    read_saved_simulations_holding_only_v1_simulations,
)
from policyengine_api.services.v2.saved_record_migration.database_connectors.reads_v1_records import (  # noqa: E501  # a dotted module path cannot be wrapped
    read_v1_household_snapshot,
    read_v1_policy_snapshot,
    read_v1_report,
    read_v1_report_result,
    read_v1_simulations,
)
from policyengine_api.services.v2.saved_record_migration.database_connectors.updates import (  # noqa: E501  # a dotted module path cannot be wrapped
    set_saved_household_household,
    set_saved_reform_policy,
    set_saved_report_report,
)
from policyengine_api.services.v2.saved_record_migration.transformations import (
    api_v1_budgetary_impact,
    api_v2_report_definition,
    budget_window_size,
    closing_check,
    pending_saved_household,
    pending_saved_reform,
    pending_saved_report,
    pending_saved_simulation,
    relative_difference,
)
from policyengine_api.services.v2.saved_record_migration.types import (
    FailureReason,
    MigrationRun,
    ReportComparison,
    RowOutcome,
    SampleComparison,
    SavedRecordKind,
    SavedRecordResult,
    V1ReportKind,
)
from policyengine_api.services.v2.saved_record_migration.validators import (
    ReportSubmissionRefusedError,
    ReportSubmissionUnavailableError,
    SavedRecordMigrationRefusal,
    require_catalog_region_code,
    saved_dynamic_input,
    validate_v1_report,
)
from policyengine_api.services.v2.stored_reports.economy_results.transformations import (  # noqa: E501  # a dotted module path cannot be wrapped
    budget_impact,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultUnreadableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from sqlmodel import Session

    from policyengine_api.data.v2.catalog.region_references import RegionReference
    from policyengine_api.services.v2.households.types import (
        LegacyHouseholdSnapshot,
    )
    from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot
    from policyengine_api.services.v2.saved_record_migration.database_session import (
        SavedRecordMigrationDatabaseSession,
        V1RecordDatabaseSession,
    )
    from policyengine_api.services.v2.saved_record_migration.types import (
        ApiV2ReportDefinition,
        MigratedReportRun,
        MigrationOptions,
        PendingSavedRecord,
        PolicyMigrationPlan,
        ReportSubmitter,
        V1ReportDefinition,
    )


def _refusal(reason: FailureReason, message: str) -> SavedRecordMigrationRefusal:
    return SavedRecordMigrationRefusal(reason, message)


def _result(  # noqa: PLR0913  # the record and outcome, then each optional field
    record: PendingSavedRecord,
    outcome: RowOutcome,
    *,
    api_v2_id: UUID | None = None,
    saved_dynamic_id: UUID | None = None,
    missing_parameters: tuple[str, ...] = (),
    dropped_parameters: tuple[str, ...] = (),
    failure_reason: FailureReason | None = None,
    failure_detail: str | None = None,
    notes: tuple[str, ...] = (),
) -> SavedRecordResult:
    return SavedRecordResult(
        kind=record.kind,
        row_id=record.row_id,
        country_id=record.country_id,
        legacy_id=record.legacy_id,
        outcome=outcome,
        api_v2_id=api_v2_id,
        saved_dynamic_id=saved_dynamic_id,
        missing_parameters=missing_parameters,
        dropped_parameters=dropped_parameters,
        failure_reason=failure_reason,
        failure_detail=failure_detail,
        notes=notes,
    )


_NO_CLIENT = "this run has no client for the simulation service"
# The most an unexpected error's first line is kept to.
_ERROR_DETAIL_LENGTH = 300


def _failed(record: PendingSavedRecord, error: Exception) -> SavedRecordResult:
    """Return the result of a row ``error`` failed; the row keeps its reference.

    A refusal gives its reason and message. Any other error is
    ``unexpected_error`` with its type and its message's first line only: a
    database error's later lines hold the statement and its parameters, such
    as a household's contents, which the output mustn't carry.
    """
    if isinstance(error, SavedRecordMigrationRefusal):
        return _result(
            record,
            RowOutcome.FAILED,
            failure_reason=error.reason,
            failure_detail=str(error),
        )
    first_line = next(iter(str(error).splitlines()), "")
    return _result(
        record,
        RowOutcome.FAILED,
        failure_reason=FailureReason.UNEXPECTED_ERROR,
        failure_detail=f"{type(error).__name__}: {first_line[:_ERROR_DETAIL_LENGTH]}",
    )


def _left_for_missing_parameters(
    record: PendingSavedRecord,
    plan: PolicyMigrationPlan,
    *,
    missing_parameters: tuple[str, ...],
    drop_missing_parameters: bool,
) -> SavedRecordResult | None:
    """Return the result of a row its missing parameters leave, or None.

    ``plan`` is the plan of the row's own policy: a saved reform's, or a
    saved report's reform (its baseline without one), and
    ``missing_parameters`` every policy's of the row.
    """
    if missing_parameters and not drop_missing_parameters:
        return _result(
            record,
            RowOutcome.MISSING_PARAMETERS,
            missing_parameters=missing_parameters,
        )
    if plan.every_parameter_missing:
        return _result(
            record,
            RowOutcome.EVERY_PARAMETER_MISSING,
            missing_parameters=missing_parameters,
        )
    return None


class V2SavedRecordMigrationService:
    """Migrate saved records' API v1 references, one saved record at a time."""

    def __init__(
        self,
        database_session: SavedRecordMigrationDatabaseSession,
        v1_database_session: V1RecordDatabaseSession,
        *,
        report_submitter: ReportSubmitter | None = None,
        running_policyengine_version: str = POLICYENGINE_VERSION,
        region_references: Callable[[str], tuple[RegionReference, ...]] = (
            load_region_references
        ),
    ) -> None:
        """Use ``database_session`` for API v2 and ``v1_database_session`` for API v1.

        ``report_submitter`` asks the simulation service for reports; a dry
        run doesn't need one. Copies bind to the catalog of
        ``running_policyengine_version``, the running .py version's.
        """
        self._database_session = database_session
        self._v1_database_session = v1_database_session
        self._report_submitter = report_submitter
        self._running_policyengine_version = running_policyengine_version
        self._region_references = region_references
        self._references_by_country: dict[str, tuple[RegionReference, ...]] = {}

    def migrate(self, options: MigrationOptions) -> MigrationRun:
        """Migrate the rows ``options`` selects, then check what is left."""
        reports_this_run: dict[tuple[str, int, int | None], SavedRecordResult] = {}
        results = tuple(
            self._migrate_record(record, options, reports_this_run)
            for record in self._pending(options, limit=options.limit)
        )
        remaining: dict[SavedRecordKind, set[UUID]] = {
            kind: set() for kind in options.kinds
        }
        for record in self._pending(options, limit=None):
            remaining[record.kind].add(record.row_id)
        return MigrationRun(
            options=options,
            policyengine_version=self._running_policyengine_version,
            results=results,
            closing_check=closing_check(remaining, results),
        )

    def compare_sample(
        self,
        *,
        size: int,
        country_ids: tuple[str, ...],
        user_ids: tuple[UUID, ...] | None = None,
    ) -> SampleComparison:
        """Put up to ``size`` migrated reports' run results next to API v1's.

        Each is a migrated economy report with a successful run: API v1's
        stored budgetary impact and the run's, with their package versions.
        It writes nothing and starts no run. ``user_ids`` keeps it to those
        owners' saved reports.
        """
        with self._database_session.read() as session:
            runs = read_migrated_economy_report_runs(
                session, country_ids=country_ids, user_ids=user_ids, limit=size
            )
            run_results = {
                run.report_run_id: self._run_budgetary_impact(session, run)
                for run in runs
            }
        comparisons = []
        for run in runs:
            with self._v1_database_session.read() as session:
                v1_result = read_v1_report_result(
                    session, country_id=run.country_id, report_id=run.legacy_report_id
                )
            v1_value = (
                None if v1_result is None else api_v1_budgetary_impact(v1_result.output)
            )
            run_value, run_note = run_results[run.report_run_id]
            comparisons.append(
                ReportComparison(
                    country_id=run.country_id,
                    legacy_report_id=run.legacy_report_id,
                    report_id=run.report_id,
                    report_run_id=run.report_run_id,
                    api_v1_budgetary_impact=v1_value,
                    api_v1_country_package_version=(
                        None if v1_result is None else v1_result.country_package_version
                    ),
                    api_v2_budgetary_impact=run_value,
                    api_v2_country_package_version=run.country_package_version,
                    relative_difference=relative_difference(v1_value, run_value),
                    note=(
                        run_note
                        if run_note is not None or v1_value is not None
                        else "API v1 stored no budgetary impact for this report"
                    ),
                )
            )
        return SampleComparison(
            size=size, country_ids=country_ids, comparisons=tuple(comparisons)
        )

    @staticmethod
    def _run_budgetary_impact(
        session: Session, run: MigratedReportRun
    ) -> tuple[float | None, str | None]:
        """Return the run's budgetary impact, or None and why it can't be read."""
        try:
            return (
                budget_impact(
                    country_id=run.country_id,
                    budget_summary=read_budget_summary_rows(session, run.report_run_id),
                ).budgetary_impact,
                None,
            )
        except EconomyResultUnreadableError as error:
            return None, f"the run's budget can't be read: {error}"

    def _pending(
        self, options: MigrationOptions, *, limit: int | None
    ) -> list[PendingSavedRecord]:
        """Return the rows of the chosen kinds holding only an API v1 reference.

        Saved reforms come first, then households and reports, which reuse
        the copies they made, then simulations.
        """
        countries = options.country_ids
        users = options.user_ids
        pending: list[PendingSavedRecord] = []
        with self._database_session.read() as session:
            if SavedRecordKind.SAVED_REFORM in options.kinds:
                pending.extend(
                    pending_saved_reform(row)
                    for row in read_saved_reforms_holding_only_v1_policies(
                        session, country_ids=countries, user_ids=users, limit=limit
                    )
                )
            if SavedRecordKind.SAVED_HOUSEHOLD in options.kinds:
                pending.extend(
                    pending_saved_household(row)
                    for row in read_saved_households_holding_only_v1_households(
                        session, country_ids=countries, user_ids=users, limit=limit
                    )
                )
            if SavedRecordKind.SAVED_REPORT in options.kinds:
                pending.extend(
                    pending_saved_report(row)
                    for row in read_saved_reports_holding_only_v1_reports(
                        session, country_ids=countries, user_ids=users, limit=limit
                    )
                )
            if SavedRecordKind.SAVED_SIMULATION in options.kinds:
                pending.extend(
                    pending_saved_simulation(row)
                    for row in read_saved_simulations_holding_only_v1_simulations(
                        session, country_ids=countries, user_ids=users, limit=limit
                    )
                )
        return pending

    def _migrate_record(
        self,
        record: PendingSavedRecord,
        options: MigrationOptions,
        reports_this_run: dict[tuple[str, int, int | None], SavedRecordResult],
    ) -> SavedRecordResult:
        try:
            if record.kind is SavedRecordKind.SAVED_REFORM:
                return self._migrate_saved_reform(record, options)
            if record.kind is SavedRecordKind.SAVED_HOUSEHOLD:
                return self._migrate_saved_household(record, options)
            if record.kind is SavedRecordKind.SAVED_REPORT:
                return self._migrate_saved_report(record, options, reports_this_run)
            return _result(record, RowOutcome.NOT_MIGRATED)
        except Exception as error:  # noqa: BLE001  # recorded on its row, so the run still prints every row's result
            return _failed(record, error)

    def _session(self, options: MigrationOptions) -> AbstractContextManager[Session]:
        """Open a transaction that commits for a run, or a read for a dry run."""
        return (
            self._database_session.transaction()
            if options.apply
            else self._database_session.read()
        )

    # Saved reforms.

    def _migrate_saved_reform(
        self, record: PendingSavedRecord, options: MigrationOptions
    ) -> SavedRecordResult:
        from policyengine_api.services.v2.saved_record_migration.copies.services import (  # noqa: E501  # a dotted module path cannot be wrapped
            plan_policy_in_session,
            store_policy_in_session,
        )
        from policyengine_api.services.v2.user_dynamics.services import (
            create_user_dynamic_in_session,
        )

        snapshot = self._v1_policy(record.country_id, record.legacy_id)
        with self._session(options) as session:
            plan = plan_policy_in_session(
                session,
                snapshot,
                drop_missing_parameters=options.drop_missing_parameters,
                running_policyengine_version=self._running_policyengine_version,
            )
            left = _left_for_missing_parameters(
                record,
                plan,
                missing_parameters=plan.missing_parameters,
                drop_missing_parameters=options.drop_missing_parameters,
            )
            if left is not None:
                return left
            if plan.sets_dynamic_values:
                # The saved dynamic the assumptions get must take the saved
                # reform's name and description; the copy's ID isn't known
                # yet, so a placeholder stands for it.
                saved_dynamic_input(record, plan.existing_dynamic_id or UUID(int=0))
            if not options.apply:
                return _result(
                    record,
                    RowOutcome.MIGRATED,
                    api_v2_id=plan.existing_policy_id,
                    dropped_parameters=plan.missing_parameters,
                )
            stored = store_policy_in_session(
                session,
                plan,
                running_policyengine_version=self._running_policyengine_version,
            )
            if not set_saved_reform_policy(
                session,
                row_id=record.row_id,
                legacy_policy_id=record.legacy_id,
                policy_id=stored.policy_id,
            ):
                msg = "the saved reform no longer holds only its API v1 policy"
                raise _refusal(FailureReason.ROW_CHANGED, msg)
            saved_dynamic_id = (
                None
                if stored.dynamic_id is None
                else create_user_dynamic_in_session(
                    session, saved_dynamic_input(record, stored.dynamic_id)
                ).id
            )
        return _result(
            record,
            RowOutcome.MIGRATED,
            api_v2_id=stored.policy_id,
            saved_dynamic_id=saved_dynamic_id,
            dropped_parameters=plan.missing_parameters,
        )

    # Policies.

    def _v1_policy(self, country_id: str, policy_id: int) -> LegacyPolicySnapshot:
        with self._v1_database_session.read() as session:
            try:
                snapshot = read_v1_policy_snapshot(
                    session, country_id=country_id, policy_id=policy_id
                )
            except ValidationError as error:
                msg = f"API v1 policy {policy_id} can't be read: {error}"
                raise _refusal(FailureReason.POLICY_NOT_COPYABLE, msg) from error
        if snapshot is None:
            msg = f"API v1 policy {policy_id} doesn't exist"
            raise _refusal(FailureReason.V1_RECORD_NOT_FOUND, msg)
        return snapshot

    # Saved households.

    def _v1_household(
        self, country_id: str, household_id: int
    ) -> LegacyHouseholdSnapshot:
        with self._v1_database_session.read() as session:
            try:
                snapshot = read_v1_household_snapshot(
                    session, country_id=country_id, household_id=household_id
                )
            except ValidationError as error:
                msg = f"API v1 household {household_id} can't be read: {error}"
                raise _refusal(FailureReason.HOUSEHOLD_NOT_COPYABLE, msg) from error
        if snapshot is None:
            msg = f"API v1 household {household_id} doesn't exist"
            raise _refusal(FailureReason.V1_RECORD_NOT_FOUND, msg)
        return snapshot

    def _migrate_saved_household(
        self, record: PendingSavedRecord, options: MigrationOptions
    ) -> SavedRecordResult:
        from policyengine_api.services.v2.saved_record_migration.copies.services import (  # noqa: E501  # a dotted module path cannot be wrapped
            household_copy_in_session,
        )

        snapshot = self._v1_household(record.country_id, record.legacy_id)
        with self._session(options) as session:
            household_id, _ = household_copy_in_session(
                session, snapshot, apply=options.apply
            )
            if options.apply and (
                household_id is None
                or not set_saved_household_household(
                    session,
                    row_id=record.row_id,
                    legacy_household_id=record.legacy_id,
                    household_id=household_id,
                )
            ):
                msg = "the saved household no longer holds only its API v1 household"
                raise _refusal(FailureReason.ROW_CHANGED, msg)
        return _result(record, RowOutcome.MIGRATED, api_v2_id=household_id)

    # Saved reports.

    def _v1_report(
        self, record: PendingSavedRecord
    ) -> tuple[
        V1ReportDefinition,
        dict[int, LegacyPolicySnapshot],
        LegacyHouseholdSnapshot | None,
    ]:
        """Read the API v1 report's definition, its policies and its household."""
        with self._v1_database_session.read() as session:
            report = read_v1_report(
                session, country_id=record.country_id, report_id=record.legacy_id
            )
            if report is None:
                msg = f"API v1 report {record.legacy_id} doesn't exist"
                raise _refusal(FailureReason.V1_RECORD_NOT_FOUND, msg)
            simulation_ids = {report.simulation_1_id}
            if report.simulation_2_id is not None:
                simulation_ids.add(report.simulation_2_id)
            simulations = read_v1_simulations(
                session, country_id=record.country_id, simulation_ids=simulation_ids
            )
        baseline = simulations.get(report.simulation_1_id)
        if baseline is None:
            msg = f"API v1 report {record.legacy_id}'s first simulation doesn't exist"
            raise _refusal(FailureReason.V1_REPORT_UNREADABLE, msg)
        reform = (
            None
            if report.simulation_2_id is None
            else simulations.get(report.simulation_2_id)
        )
        definition = validate_v1_report(report, baseline, reform)
        policy_ids = {definition.baseline_policy_id}
        if definition.reform_policy_id is not None:
            policy_ids.add(definition.reform_policy_id)
        snapshots = {
            policy_id: self._v1_policy(record.country_id, policy_id)
            for policy_id in sorted(policy_ids)
        }
        household = (
            None
            if definition.legacy_household_id is None
            else self._v1_household(record.country_id, definition.legacy_household_id)
        )
        return definition, snapshots, household

    def _report_id(self, definition: ApiV2ReportDefinition) -> UUID:
        """Ask the simulation service to find or create the report."""
        if self._report_submitter is None:
            raise _refusal(FailureReason.SIMULATION_SERVICE_UNAVAILABLE, _NO_CLIENT)
        try:
            return self._report_submitter.find_or_create_report(definition)
        except ReportSubmissionRefusedError as error:
            msg = f"{error.code}: {error}"
            raise _refusal(FailureReason.REPORT_REFUSED, msg) from error
        except ReportSubmissionUnavailableError as error:
            msg = f"the simulation service can't answer: {error}"
            raise _refusal(FailureReason.SIMULATION_SERVICE_UNAVAILABLE, msg) from error

    def _country_regions(self, country_id: str) -> tuple[RegionReference, ...]:
        if country_id not in self._references_by_country:
            self._references_by_country[country_id] = self._region_references(
                country_id
            )
        return self._references_by_country[country_id]

    def _point_saved_report(self, record: PendingSavedRecord, report_id: UUID) -> None:
        with self._database_session.transaction() as session:
            if not set_saved_report_report(
                session,
                row_id=record.row_id,
                legacy_report_id=record.legacy_id,
                report_id=report_id,
            ):
                msg = "the saved report no longer holds only its API v1 report"
                raise _refusal(FailureReason.ROW_CHANGED, msg)

    def _migrate_saved_report(
        self,
        record: PendingSavedRecord,
        options: MigrationOptions,
        reports_this_run: dict[tuple[str, int, int | None], SavedRecordResult],
    ) -> SavedRecordResult:
        """Give a saved report its API v1 report's report, found once per run.

        What happens to the report doesn't depend on the saved row, so it is
        worked out once for each API v1 report and window in a run, whatever
        its outcome, and only then is each saved row of it pointed at the
        report.
        """
        window = budget_window_size(record.budget_window_years)
        report_key = (record.country_id, record.legacy_id, window)
        report = reports_this_run.get(report_key)
        if report is None:
            try:
                report = self._report_of(record, options, window)
            except Exception as error:  # noqa: BLE001  # recorded for every saved report of it, so the run goes on
                report = _failed(record, error)
            reports_this_run[report_key] = report
        if (
            options.apply
            and report.outcome is RowOutcome.MIGRATED
            and report.api_v2_id is not None
        ):
            self._point_saved_report(record, report.api_v2_id)
        return replace(report, row_id=record.row_id)

    def _report_of(
        self, record: PendingSavedRecord, options: MigrationOptions, window: int | None
    ) -> SavedRecordResult:
        """Find or create the report of the saved report's API v1 report.

        Its copies are committed before the simulation service is asked for
        the report. The result names the report, or why there is none; it
        doesn't point the saved row at it.
        """
        from policyengine_api.services.v2.saved_record_migration.copies.services import (  # noqa: E501  # a dotted module path cannot be wrapped
            household_copy_in_session,
            plan_policy_in_session,
            report_side_in_session,
        )

        if options.apply and self._report_submitter is None:
            raise _refusal(FailureReason.SIMULATION_SERVICE_UNAVAILABLE, _NO_CLIENT)
        definition, snapshots, household = self._v1_report(record)
        region_code = (
            require_catalog_region_code(
                record.country_id,
                definition.region or "",
                self._country_regions(record.country_id),
            )
            if definition.kind is V1ReportKind.ECONOMY
            else None
        )
        with self._session(options) as session:
            plans = {
                policy_id: plan_policy_in_session(
                    session,
                    snapshot,
                    drop_missing_parameters=options.drop_missing_parameters,
                    running_policyengine_version=self._running_policyengine_version,
                )
                for policy_id, snapshot in snapshots.items()
            }
            missing = tuple(
                sorted(
                    {
                        name
                        for plan in plans.values()
                        for name in plan.missing_parameters
                    }
                )
            )
            own_policy_id = (
                definition.baseline_policy_id
                if definition.reform_policy_id is None
                else definition.reform_policy_id
            )
            left = _left_for_missing_parameters(
                record,
                plans[own_policy_id],
                missing_parameters=missing,
                drop_missing_parameters=options.drop_missing_parameters,
            )
            if left is not None:
                return left
            sides = {
                policy_id: report_side_in_session(
                    session,
                    plan,
                    apply=options.apply,
                    running_policyengine_version=self._running_policyengine_version,
                )
                for policy_id, plan in plans.items()
            }
            household_id, household_year = (
                (None, None)
                if household is None
                else household_copy_in_session(session, household, apply=options.apply)
            )
        notes = (
            (
                f"the report calculates its household's year, {household_year}, "
                f"not the API v1 report's {definition.year}",
            )
            if household is not None and household_year != definition.year
            else ()
        )
        report_id = (
            self._report_id(
                api_v2_report_definition(
                    definition,
                    baseline=sides[definition.baseline_policy_id],
                    reform=(
                        None
                        if definition.reform_policy_id is None
                        else sides[definition.reform_policy_id]
                    ),
                    region_code=region_code,
                    household_id=household_id,
                    budget_window_years=window,
                )
            )
            if options.apply
            else None
        )
        return _result(
            record,
            RowOutcome.MIGRATED,
            api_v2_id=report_id,
            dropped_parameters=missing,
            notes=notes,
        )

"""Conversions the one-time saved-record migration makes (D4 · 1).

They read saved records' rows into pending records, keep an API v1 policy's
parameters that the running catalog still has, build the API v2 report
definition, and work out the closing check and the command's JSON document.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import TYPE_CHECKING

from policyengine_api.services.v2.saved_record_migration.types import (
    ApiV2ReportDefinition,
    ApiV2ReportKind,
    ClosingCheck,
    PendingSavedRecord,
    RemainingV1References,
    RowOutcome,
    SavedRecordKind,
    V1ReportKind,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        UserHouseholdAssociation,
        UserPolicy,
        UserReportAssociation,
        UserSimulationAssociation,
    )
    from policyengine_api.dynamic_parameters import LegacyPolicySplit
    from policyengine_api.services.v2.policies.types import LegacyPolicySnapshot
    from policyengine_api.services.v2.saved_record_migration.types import (
        MigrationRun,
        PolicySide,
        SampleComparison,
        SavedRecordResult,
        V1ReportDefinition,
    )

# A saved report's window of one year is the report itself.
_SHORTEST_BUDGET_WINDOW = 2
# Outcomes that leave a row on its API v1 reference, by the count they go to.
_LEFT_OUTCOMES = {
    RowOutcome.MISSING_PARAMETERS: "missing_parameters",
    RowOutcome.EVERY_PARAMETER_MISSING: "every_parameter_missing",
    RowOutcome.FAILED: "failed",
    RowOutcome.NOT_MIGRATED: "not_migrated",
}


def pending_saved_reform(row: UserPolicy) -> PendingSavedRecord:
    """Read a saved reform holding only its API v1 policy."""
    if row.legacy_policy_id is None:
        msg = "a pending saved reform holds an API v1 policy"
        raise ValueError(msg)
    return PendingSavedRecord(
        kind=SavedRecordKind.SAVED_REFORM,
        row_id=row.id,
        user_id=row.user_id,
        country_id=row.country_id,
        legacy_id=row.legacy_policy_id,
        name=row.name,
        description=row.description,
    )


def pending_saved_report(row: UserReportAssociation) -> PendingSavedRecord:
    """Read a saved report holding only its API v1 report output."""
    if row.legacy_report_id is None:
        msg = "a pending saved report holds an API v1 report"
        raise ValueError(msg)
    if row.user_id is None:
        msg = "a pending saved report has a user, unlike a team report"
        raise ValueError(msg)
    return PendingSavedRecord(
        kind=SavedRecordKind.SAVED_REPORT,
        row_id=row.id,
        user_id=row.user_id,
        country_id=row.country_id,
        legacy_id=row.legacy_report_id,
        name=row.name,
        description=row.description,
        budget_window_years=row.budget_window_years,
    )


def pending_saved_household(row: UserHouseholdAssociation) -> PendingSavedRecord:
    """Read a saved household holding only its API v1 household."""
    if row.legacy_household_id is None:
        msg = "a pending saved household holds an API v1 household"
        raise ValueError(msg)
    return PendingSavedRecord(
        kind=SavedRecordKind.SAVED_HOUSEHOLD,
        row_id=row.id,
        user_id=row.user_id,
        country_id=row.country_id,
        legacy_id=row.legacy_household_id,
        name=row.name,
        description=row.description,
    )


def pending_saved_simulation(row: UserSimulationAssociation) -> PendingSavedRecord:
    """Read a saved simulation holding only its API v1 simulation."""
    if row.legacy_simulation_id is None:
        msg = "a pending saved simulation holds an API v1 simulation"
        raise ValueError(msg)
    return PendingSavedRecord(
        kind=SavedRecordKind.SAVED_SIMULATION,
        row_id=row.id,
        user_id=row.user_id,
        country_id=row.country_id,
        legacy_id=row.legacy_simulation_id,
        name=row.name,
        description=row.description,
    )


def kept_policy_snapshot(
    snapshot: LegacyPolicySnapshot,
    split: LegacyPolicySplit,
    *,
    missing: Collection[str],
) -> LegacyPolicySnapshot:
    """Return the API v1 policy without the parameters the running catalog lacks.

    ``split`` is the snapshot's split, whose names are the parameters'
    current ones (the UK's old labour-supply spelling rewritten), and
    ``missing`` the names among them that the catalog lacks. The other fields
    are the snapshot's.
    """
    kept = {
        name: values
        for name, values in {**split.policy_values, **split.dynamic_values}.items()
        if name not in missing
    }
    return snapshot.model_copy(update={"policy_json": kept})


def budget_window_size(budget_window_years: int | None) -> int | None:
    """Return a saved report's budget window, or None when it isn't one.

    A saved window of one year is the report itself, so only two years or
    more make a budget window.
    """
    if budget_window_years is None or budget_window_years < _SHORTEST_BUDGET_WINDOW:
        return None
    return budget_window_years


def api_v2_report_definition(  # noqa: PLR0913  # the API v1 definition, then each part the copies give
    definition: V1ReportDefinition,
    *,
    baseline: PolicySide,
    reform: PolicySide | None,
    region_code: str | None,
    household_id: UUID | None,
    budget_window_years: int | None,
) -> ApiV2ReportDefinition:
    """Return the report the simulation service is asked to find or create.

    A household report names its household and calculates the household's
    own year. An economy report names its year and region, and is a budget
    window when the saved report kept a window of two or more years.
    """
    if definition.kind is V1ReportKind.HOUSEHOLD:
        return ApiV2ReportDefinition(
            country_id=definition.country_id,
            kind=ApiV2ReportKind.HOUSEHOLD,
            baseline=baseline,
            reform=reform,
            year=None,
            region_code=None,
            budget_window_size=None,
            household_id=household_id,
        )
    window = budget_window_size(budget_window_years)
    return ApiV2ReportDefinition(
        country_id=definition.country_id,
        kind=(
            ApiV2ReportKind.ECONOMY if window is None else ApiV2ReportKind.BUDGET_WINDOW
        ),
        baseline=baseline,
        reform=reform,
        year=definition.year,
        region_code=region_code,
        budget_window_size=window,
        household_id=None,
    )


def closing_check(
    remaining: Mapping[SavedRecordKind, Collection[UUID]],
    results: Sequence[SavedRecordResult],
) -> ClosingCheck:
    """Count the rows still holding only an API v1 reference by what the run did.

    ``remaining`` holds, for each kind the run took, the rows holding only an
    API v1 reference when the run ended; the check covers those kinds only. A
    row the run migrated, or in a dry run would migrate, isn't counted. Any
    other row is counted by its outcome, and one the run has no result for as
    not attempted. The check passes when nothing failed and nothing was left
    unattempted.
    """
    outcomes = {(result.kind, result.row_id): result.outcome for result in results}
    counted: list[RemainingV1References] = []
    for kind in SavedRecordKind:
        if kind not in remaining:
            continue
        counts: Counter[str] = Counter()
        for row_id in remaining.get(kind, ()):
            outcome = outcomes.get((kind, row_id))
            if outcome is RowOutcome.MIGRATED:
                continue
            counts["not_attempted" if outcome is None else _LEFT_OUTCOMES[outcome]] += 1
        counted.append(
            RemainingV1References(
                kind=kind,
                missing_parameters=counts["missing_parameters"],
                every_parameter_missing=counts["every_parameter_missing"],
                failed=counts["failed"],
                not_attempted=counts["not_attempted"],
                not_migrated=counts["not_migrated"],
            )
        )
    return ClosingCheck(
        remaining=tuple(counted),
        passed=all(item.failed == 0 and item.not_attempted == 0 for item in counted),
    )


def _optional_text(value: object | None) -> str | None:
    return None if value is None else str(value)


def _result_document(result: SavedRecordResult) -> dict[str, object]:
    return {
        "kind": result.kind.value,
        "row_id": str(result.row_id),
        "country_id": result.country_id,
        "legacy_id": result.legacy_id,
        "outcome": result.outcome.value,
        "api_v2_id": _optional_text(result.api_v2_id),
        "saved_dynamic_id": _optional_text(result.saved_dynamic_id),
        "missing_parameters": list(result.missing_parameters),
        "dropped_parameters": list(result.dropped_parameters),
        "failure_reason": (
            None if result.failure_reason is None else result.failure_reason.value
        ),
        "failure_detail": result.failure_detail,
        "notes": list(result.notes),
    }


def migration_document(run: MigrationRun) -> dict[str, object]:
    """Return the run as the JSON document the command prints.

    It holds the options, counts of each kind's rows by outcome, every row's
    result (a rollback clears the API v2 reference of the rows it
    lists as migrated), and the closing check.
    """
    counts: dict[str, dict[str, int]] = {kind.value: {} for kind in run.options.kinds}
    for result in run.results:
        by_outcome = counts[result.kind.value]
        by_outcome[result.outcome.value] = by_outcome.get(result.outcome.value, 0) + 1
    return {
        "mode": "migrate" if run.options.apply else "dry_run",
        "drop_missing_parameters": run.options.drop_missing_parameters,
        "countries": list(run.options.country_ids),
        "kinds": [kind.value for kind in run.options.kinds],
        "limit": run.options.limit,
        "user_ids": (
            None
            if run.options.user_ids is None
            else [str(user_id) for user_id in run.options.user_ids]
        ),
        "policyengine_version": run.policyengine_version,
        "counts": counts,
        "rows": [_result_document(result) for result in run.results],
        "closing_check": {
            "passed": run.closing_check.passed,
            "remaining": {
                item.kind.value: {
                    "missing_parameters": item.missing_parameters,
                    "every_parameter_missing": item.every_parameter_missing,
                    "failed": item.failed,
                    "not_attempted": item.not_attempted,
                    "not_migrated": item.not_migrated,
                }
                for item in run.closing_check.remaining
            },
        },
        "sample_comparison": (
            "not run: run the command with --compare-sample N for it"
        ),
    }


def api_v1_budgetary_impact(output: object) -> float | None:
    """Return the budgetary impact an API v1 economy report output stored, if any.

    API v1 stored the result as JSON, in some older rows as a JSON string; a
    budget-window or household output, or none, has no single figure.
    """
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except ValueError:
            return None
    if not isinstance(output, dict):
        return None
    budget = output.get("budget")
    value = budget.get("budgetary_impact") if isinstance(budget, dict) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def relative_difference(
    v1_value: float | None, api_v2_value: float | None
) -> float | None:
    """Return the API v2 value's difference from API v1's, as a fraction of API v1's.

    None without both values, or when API v1's is zero.
    """
    if v1_value is None or api_v2_value is None or v1_value == 0:
        return None
    return (api_v2_value - v1_value) / abs(v1_value)


def sample_comparison_document(comparison: SampleComparison) -> dict[str, object]:
    """Return the sample comparison as the JSON document the command prints."""
    return {
        "mode": "compare_sample",
        "sample_size": comparison.size,
        "countries": list(comparison.country_ids),
        "reports": [
            {
                "country_id": item.country_id,
                "legacy_report_id": item.legacy_report_id,
                "report_id": str(item.report_id),
                "report_run_id": str(item.report_run_id),
                "api_v1_budgetary_impact": item.api_v1_budgetary_impact,
                "api_v1_country_package_version": item.api_v1_country_package_version,
                "api_v2_budgetary_impact": (item.api_v2_budgetary_impact),
                "api_v2_country_package_version": (item.api_v2_country_package_version),
                "relative_difference": item.relative_difference,
                "note": item.note,
            }
            for item in comparison.comparisons
        ],
    }

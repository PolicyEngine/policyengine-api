"""Read a household report run's failure documents and calculated variables."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.services.v2.household_calculations.types import (
    StoredExecutionFailure,
)
from policyengine_api.services.v2.stored_reports.household_results.types import (
    CalculatedVariables,
    HouseholdReportFailure,
    HouseholdReportSideFailure,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from uuid import UUID

    from policyengine_api.data.v2.models import ReportRun
    from policyengine_api.services.v2.stored_reports.household_results.types import (
        HouseholdResultRows,
    )


def _side_failure(
    rows: HouseholdResultRows, simulation_run_id: UUID | None
) -> HouseholdReportSideFailure | None:
    """Return the side's failure, or None without a readable failure document."""
    if simulation_run_id is None:
        return None
    try:
        document = StoredExecutionFailure.model_validate(
            rows.documents.get(simulation_run_id)
        )
    except ValidationError:
        return None
    error = document.error
    return HouseholdReportSideFailure(
        code=error.code,
        message=error.message,
        input_errors=tuple(error.input_errors),
        spm_error=error.spm_error,
    )


def household_report_failure(
    report_run: ReportRun, rows: HouseholdResultRows
) -> HouseholdReportFailure:
    """Return why each side of a failed report run failed, where it says.

    A side with no failure document, or one that cannot be read, gives None:
    a failure is never made unreadable by its document.
    """
    return HouseholdReportFailure(
        baseline=_side_failure(rows, report_run.baseline_simulation_run_id),
        reform=_side_failure(rows, report_run.reform_simulation_run_id),
    )


def calculated_variables(
    report_run: ReportRun, listed: Mapping[UUID, Sequence[str]]
) -> CalculatedVariables:
    """Return the variables each side's simulation run calculates.

    ``listed`` holds each simulation run's ``household_run_variables`` list;
    a side whose run is absent from it calculates every variable (None).
    """
    reform_run_id = report_run.reform_simulation_run_id

    def side(simulation_run_id: UUID | None) -> tuple[str, ...] | None:
        names = None if simulation_run_id is None else listed.get(simulation_run_id)
        return None if names is None else tuple(names)

    return CalculatedVariables(
        baseline=side(report_run.baseline_simulation_run_id),
        reform=side(reform_run_id),
    )

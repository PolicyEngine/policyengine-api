"""Checks of the extra calculations of household report runs.

API v1 reads a calculation, and checks a report and its run before asking the
simulation service for more calculations of the run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.data.v2.models import ReportRunStatus, SimulationStatus
from policyengine_api.services.v2.household_calculations.types import (
    StoredExecutionResult,
)
from policyengine_api.services.v2.stored_reports.transformations import report_kind
from policyengine_api.services.v2.stored_reports.validators import (
    ReportRunNotFoundError,
    StoredReportNotFoundError,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.data.v2.models import (
        HouseholdRunCalculation,
        Report,
        ReportRun,
    )
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationOutput,
    )


class HouseholdRunCalculationNotFoundError(LookupError):
    """No extra calculation of that ID is of one of the country's runs."""


class HouseholdRunCalculationStorageError(RuntimeError):
    """The database could not be read."""


class HouseholdRunCalculationResultUnreadableError(RuntimeError):
    """A succeeded calculation's stored result is not a readable result document."""


class HouseholdCalculationsNotAvailableError(ValueError):
    """The report isn't a household report, so its runs have no extra calculations."""


class ReportRunFailedError(RuntimeError):
    """The run failed, so it has no households to calculate more of.

    Running the report again gives a run whose calculations may be asked for.
    """


class HouseholdRunCalculationsUnreadableError(RuntimeError):
    """The simulation service named the run's calculations; they can't be read back.

    They exist, so the caller reads each by ID rather than asking again. The
    error's cause is the read's own failure, if any.
    """

    def __init__(
        self,
        *,
        country_id: str,
        report_id: UUID,
        run_id: UUID,
        baseline_calculation_id: UUID,
        reform_calculation_id: UUID | None,
    ) -> None:
        """Name the report run and each side's calculation."""
        self.country_id = country_id
        self.report_id = report_id
        self.run_id = run_id
        self.baseline_calculation_id = baseline_calculation_id
        self.reform_calculation_id = reform_calculation_id
        super().__init__(
            f"Extra calculations of report {report_id}'s run {run_id} could "
            "not be read back"
        )


def require_household_report(
    report: Report | None, *, country_id: str, report_id: UUID
) -> Report:
    """Return the country's household report.

    Raise StoredReportNotFoundError when the country has no such report, and
    HouseholdCalculationsNotAvailableError for any other kind of report.
    """
    if report is None:
        msg = f"Report {report_id} was not found in country {country_id!r}"
        raise StoredReportNotFoundError(msg)
    if report_kind(report) != "household":
        msg = (
            "Only a household report's runs have extra calculations; report "
            f"{report_id} is not a household report."
        )
        raise HouseholdCalculationsNotAvailableError(msg)
    return report


def require_calculable_run(
    run: ReportRun | None, *, report_id: UUID, run_id: UUID
) -> ReportRun:
    """Return the report's run, unless it failed.

    A pending, running or succeeded run passes. Raise ReportRunNotFoundError
    when the report has no such run, and ReportRunFailedError for a failed
    one.
    """
    if run is None:
        msg = f"Report {report_id} has no run {run_id}"
        raise ReportRunNotFoundError(msg)
    if run.status is ReportRunStatus.FAILED:
        msg = (
            f"Report run {run_id} failed. Run the report again, then request "
            "the calculations of its new run."
        )
        raise ReportRunFailedError(msg)
    return run


def require_calculation(
    calculation: HouseholdRunCalculation | None, *, calculation_id: UUID
) -> HouseholdRunCalculation:
    """Return the calculation, or raise HouseholdRunCalculationNotFoundError."""
    if calculation is None:
        msg = f"Household run calculation {calculation_id} not found."
        raise HouseholdRunCalculationNotFoundError(msg)
    return calculation


def calculated_household(
    calculation: HouseholdRunCalculation,
) -> HouseholdCalculationOutput | None:
    """Return a succeeded calculation's household; None for any other status.

    A succeeded calculation holds the household function's version 1 result
    document, as a household job does; raise
    HouseholdRunCalculationResultUnreadableError when it does not.
    """
    if calculation.status is not SimulationStatus.SUCCEEDED:
        return None
    try:
        document = StoredExecutionResult.model_validate(calculation.result)
    except ValidationError as error:
        msg = f"Household run calculation {calculation.id} has an unreadable result."
        raise HouseholdRunCalculationResultUnreadableError(msg) from error
    return document.calculation_output()

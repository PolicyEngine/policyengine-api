"""Checks that a report run has survey households to give, and that its files agree."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from policyengine_api.data.v2.models import ReportRunStatus
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputUnreadableError,
)
from policyengine_api.services.v2.stored_reports.survey_households.types import (
    StoredHouseholdColumns,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from policyengine_api.data.v2.models import ReportRun
    from policyengine_api.services.v2.stored_reports.types import StoredReportRows

# Only the US national dataset is public, so UK survey households are never
# given.
SURVEY_HOUSEHOLD_COUNTRY = "us"
SURVEY_HOUSEHOLD_REGION = "us"


class SurveyHouseholdsNotAvailableError(ValueError):
    """The report isn't one whose survey households are given."""


class ReportRunNotSucceededError(ValueError):
    """The report has no succeeded run to read, so nothing was calculated."""


def require_survey_households_report(
    stored: StoredReportRows, *, year: int | None
) -> None:
    """Allow only a US nationwide economy report, or a year of such a budget window.

    Raise SurveyHouseholdsNotAvailableError for any other report, and for a
    budget window read without a ``year``.
    """
    report = stored.report
    if (
        report.country != SURVEY_HOUSEHOLD_COUNTRY
        or report.type == "household"
        or stored.region_code != SURVEY_HOUSEHOLD_REGION
    ):
        described = (
            "a household report"
            if report.type == "household"
            else f"of country {report.country!r} and region {stored.region_code!r}"
        )
        msg = (
            "Only a US nationwide economy report's survey households are given; "
            f"report {report.id} is {described}"
        )
        raise SurveyHouseholdsNotAvailableError(msg)
    if report.type == "budget_window" and year is None:
        msg = (
            f"Report {report.id} is a budget window, whose survey households are "
            "given for one year: name it with year"
        )
        raise SurveyHouseholdsNotAvailableError(msg)


def require_succeeded_run(stored: StoredReportRows) -> ReportRun:
    """Return the run read, or raise ReportRunNotSucceededError unless it succeeded."""
    run = stored.run
    if run is None:
        msg = f"Report {stored.report.id} has no run"
        raise ReportRunNotSucceededError(msg)
    if run.status is not ReportRunStatus.SUCCEEDED:
        msg = f"Run {run.id} of report {stored.report.id} is {run.status.value}"
        raise ReportRunNotSucceededError(msg)
    return run


def require_same_households(
    baseline_household_ids: list[Any], reform_household_ids: list[Any]
) -> None:
    """Require both files to list the same households in the same order.

    Raise SimulationOutputUnreadableError otherwise: their incomes could not
    be matched by position.
    """
    if baseline_household_ids != reform_household_ids:
        msg = "the run's two output files do not list the same households in one order"
        raise SimulationOutputUnreadableError(msg)


def require_household_columns(
    columns: Mapping[str, list[Any]],
) -> StoredHouseholdColumns:
    """Return the columns, or raise SimulationOutputUnreadableError.

    They are unreadable when a household has no finite number in one, or no
    whole number in a column of whole numbers.
    """
    try:
        return StoredHouseholdColumns.model_validate(columns)
    except ValidationError as error:
        names = sorted({str(problem["loc"][0]) for problem in error.errors()})
        msg = f"the run's output files hold unusable values of {', '.join(names)}"
        raise SimulationOutputUnreadableError(msg) from error

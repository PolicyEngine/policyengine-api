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

# Both US datasets in API v2's catalog, the national populace_us_2024 and the
# state and district populace_us_2024_acs_local, are in the public Hugging
# Face repository policyengine/populace-us, so a US nationwide or state
# report's households may be given one by one. UK survey households are never
# given: the UK's dataset is private.
SURVEY_HOUSEHOLD_COUNTRY = "us"
NATIONWIDE_REGION = "us"
STATE_REGION_PREFIX = "state/"


class SurveyHouseholdsNotAvailableError(ValueError):
    """The report isn't one whose survey households are given."""


class ReportRunNotSucceededError(ValueError):
    """The report has no succeeded run to read, so nothing was calculated."""


def require_survey_households_report(
    stored: StoredReportRows, *, year: int | None
) -> None:
    """Allow only a US nationwide or state economy report, or a year of such a window.

    A budget window is allowed on the same regions as an economy report. A state
    report's region code starts with ``state/``. Raise
    SurveyHouseholdsNotAvailableError for any other report, and for a budget
    window read without a ``year``.
    """
    report = stored.report
    region_code = stored.region_code
    if (
        report.country != SURVEY_HOUSEHOLD_COUNTRY
        or report.type == "household"
        or not _is_nationwide_or_state(region_code)
    ):
        described = (
            "a household report"
            if report.type == "household"
            else f"of country {report.country!r} and region {region_code!r}"
        )
        msg = (
            "Only a US nationwide or state economy report's survey households are "
            f"given; report {report.id} is {described}"
        )
        raise SurveyHouseholdsNotAvailableError(msg)
    if report.type == "budget_window" and year is None:
        msg = (
            f"Report {report.id} is a budget window, whose survey households are "
            "given for one year: name it with year"
        )
        raise SurveyHouseholdsNotAvailableError(msg)


def _is_nationwide_or_state(region_code: str | None) -> bool:
    """Return whether the region code is the US's or one of its states'."""
    return region_code is not None and (
        region_code == NATIONWIDE_REGION or region_code.startswith(STATE_REGION_PREFIX)
    )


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

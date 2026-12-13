"""Which years of a v2 report a read may ask for, and which run answers each.

Only a year of the report's budget window may be read, and it is answered by
that year's report run of the window run read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from policyengine_api.data.v2.models import BudgetWindowRun, Report, ReportRun
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    NotABudgetWindowError,
    require_budget_window_year,
    require_window_year_run,
)

if TYPE_CHECKING:
    from policyengine_api.data.v2.models.reports import ReportType


def stored_report(*, year: int | None, budget_window_size: int | None) -> Report:
    return Report(
        id=uuid4(),
        country="us",
        type="economy" if budget_window_size is None else "budget_window",
        tax_benefit_model_id=uuid4(),
        year=year,
        budget_window_size=budget_window_size,
    )


@pytest.mark.parametrize("year", [2026, 2027, 2028])
def test_each_year_of_the_window_may_be_read(year: int) -> None:
    window = stored_report(year=2026, budget_window_size=3)

    assert require_budget_window_year(window, year=year) is None


@pytest.mark.parametrize("year", [2025, 2029])
def test_a_year_outside_the_window_is_not_found(year: int) -> None:
    window = stored_report(year=2026, budget_window_size=3)

    with pytest.raises(BudgetWindowYearNotFoundError) as raised:
        require_budget_window_year(window, year=year)

    assert str(raised.value) == (
        f"Report {window.id}'s budget window covers 2026 to 2028, not {year}"
    )


def test_a_window_with_no_first_year_has_no_year() -> None:
    window = stored_report(year=None, budget_window_size=3)

    with pytest.raises(BudgetWindowYearNotFoundError) as raised:
        require_budget_window_year(window, year=2026)

    assert str(raised.value) == (
        f"Report {window.id}'s budget window names no first year, so it has no "
        "year 2026"
    )


@pytest.mark.parametrize(
    ("report_type", "described"),
    [("economy", "an economy report"), ("household", "a household report")],
)
def test_a_report_that_is_not_a_window_has_no_year(
    report_type: ReportType, described: str
) -> None:
    report = stored_report(year=2026, budget_window_size=None)
    report.type = report_type

    with pytest.raises(NotABudgetWindowError) as raised:
        require_budget_window_year(report, year=2026)

    assert str(raised.value) == (
        f"Report {report.id} is {described}, not a budget window, so it has no "
        "year 2026"
    )


def window_year_run(window_run: BudgetWindowRun, year: int) -> ReportRun:
    return ReportRun(
        id=uuid4(),
        report_id=window_run.report_id,
        budget_window_run_id=window_run.id,
        year=year,
        baseline_simulation_run_id=uuid4(),
        reform_simulation_run_id=uuid4(),
    )


def stored_window_run() -> BudgetWindowRun:
    return BudgetWindowRun(
        id=uuid4(), report_id=uuid4(), tax_benefit_model_version_id=uuid4()
    )


def test_a_years_run_is_the_window_runs_report_run_for_that_year() -> None:
    window_run = stored_window_run()
    year_runs = [window_year_run(window_run, year) for year in (2026, 2027)]

    found = require_window_year_run(window_run, year_runs, year=2027)

    assert found is year_runs[1]


def test_a_report_with_no_window_run_has_no_years_run() -> None:
    assert require_window_year_run(None, (), year=2027) is None


def test_a_window_run_lacking_the_year_is_unreadable() -> None:
    window_run = stored_window_run()

    with pytest.raises(BudgetWindowResultUnreadableError) as raised:
        require_window_year_run(
            window_run, [window_year_run(window_run, 2026)], year=2027
        )

    assert str(raised.value) == (
        f"budget-window run {window_run.id} has no report run for 2027"
    )

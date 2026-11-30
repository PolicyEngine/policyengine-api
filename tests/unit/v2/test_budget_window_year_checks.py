"""Which years of a v2 report a read may ask for: only those of its budget window."""

from __future__ import annotations

from uuid import uuid4

import pytest

from policyengine_api.data.v2.models import Report
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    NotABudgetWindowError,
    require_budget_window_year,
)


def stored_report(*, year: int | None, budget_window_size: int | None) -> Report:
    return Report(
        id=uuid4(),
        country="us",
        tax_benefit_model_id=uuid4(),
        year=year,
        budget_window_size=budget_window_size,
    )


@pytest.mark.parametrize("year", [2026, 2027, 2028])
def test_each_year_of_the_window_may_be_read(year: int) -> None:
    window = stored_report(year=2026, budget_window_size=3)

    assert require_budget_window_year(window, kind="budget_window", year=year) is None


@pytest.mark.parametrize("year", [2025, 2029])
def test_a_year_outside_the_window_is_not_found(year: int) -> None:
    window = stored_report(year=2026, budget_window_size=3)

    with pytest.raises(BudgetWindowYearNotFoundError) as raised:
        require_budget_window_year(window, kind="budget_window", year=year)

    assert str(raised.value) == (
        f"Report {window.id}'s budget window covers 2026 to 2028, not {year}"
    )


def test_a_window_with_no_first_year_has_no_year() -> None:
    window = stored_report(year=None, budget_window_size=3)

    with pytest.raises(BudgetWindowYearNotFoundError) as raised:
        require_budget_window_year(window, kind="budget_window", year=2026)

    assert str(raised.value) == (
        f"Report {window.id}'s budget window names no first year, so it has no "
        "year 2026"
    )


@pytest.mark.parametrize(
    ("kind", "described"),
    [("economy", "an economy report"), ("household", "a household report")],
)
def test_a_report_that_is_not_a_window_has_no_year(kind: str, described: str) -> None:
    report = stored_report(year=2026, budget_window_size=None)

    with pytest.raises(NotABudgetWindowError) as raised:
        require_budget_window_year(report, kind=kind, year=2026)

    assert str(raised.value) == (
        f"Report {report.id} is {described}, not a budget window, so it has no "
        "year 2026"
    )

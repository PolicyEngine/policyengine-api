"""Household values of variables a country model takes for one calendar month only."""

import pytest
from policyengine_uk.utils.uc_reclaim import check_reclaim_input

from policyengine_api.utils.month_only_variables import (
    MonthOnlyPeriodInput,
    find_month_only_period_inputs,
    is_one_calendar_month,
)

RECLAIM_VARIABLE = "uc_reclaim_earnings"
BENEFIT_UNIT = "your immediate family"


def household_with_reclaim_values(values: object) -> dict:
    """Return a household whose benefit unit gives ``values`` for a reclaim variable."""
    return {
        "people": {"you": {"age": {"2026": 40}}},
        "benunits": {BENEFIT_UNIT: {"members": ["you"], RECLAIM_VARIABLE: values}},
    }


@pytest.mark.parametrize("value", [100, None])
def test_a_value_for_a_year_is_refused(value: object) -> None:
    household = household_with_reclaim_values({"2026": value})

    assert find_month_only_period_inputs(household) == [
        MonthOnlyPeriodInput(
            name=RECLAIM_VARIABLE,
            path=f"household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}.2026",
        )
    ]


@pytest.mark.parametrize("value", [100, None])
def test_a_value_for_one_calendar_month_is_accepted(value: object) -> None:
    household = household_with_reclaim_values({"2026-01": value, "2026-02": value})

    assert find_month_only_period_inputs(household) == []


@pytest.mark.parametrize("period", ["2026-01-15", "2026-01-01", "month:2026-01:1"])
def test_a_month_written_another_way_or_a_day_is_refused(period: str) -> None:
    household = household_with_reclaim_values({period: 100})

    [error] = find_month_only_period_inputs(household)

    assert error.path.endswith(f".{RECLAIM_VARIABLE}.{period}")


@pytest.mark.parametrize(
    "period",
    [
        "2026-01",
        "2026-12",
        "2026",
        "2026-01-01",
        "2026-01-15",
        "month:2026-01:1",
        "month:2026-01:2",
        "year:2026",
        "2026-13",
        "January",
        "",
    ],
)
def test_the_month_rule_is_policyengine_uks(period: str) -> None:
    try:
        check_reclaim_input(period)
        policyengine_uk_accepts = True
    except ValueError:
        policyengine_uk_accepts = False

    assert is_one_calendar_month(period) is policyengine_uk_accepts


@pytest.mark.parametrize("value", [100, None, "100"])
def test_a_value_without_periods_is_refused(value: object) -> None:
    """A value without periods stands for the default period, a year."""
    household = household_with_reclaim_values(value)

    assert find_month_only_period_inputs(household) == [
        MonthOnlyPeriodInput(
            name=RECLAIM_VARIABLE,
            path=f"household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}",
            names_a_period=False,
        )
    ]


def test_the_error_names_the_variable_and_where_it_is() -> None:
    error = MonthOnlyPeriodInput(
        name=RECLAIM_VARIABLE,
        path=f"household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}.2026",
    )

    message = (
        f"Household variable `{RECLAIM_VARIABLE}` takes values for one calendar "
        "month at a time, written as YYYY-MM such as 2026-01, but "
        f"`household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}.2026` names "
        "another period."
    )
    assert error.message == message
    assert error.to_dict() == {
        "type": "household_period",
        "name": RECLAIM_VARIABLE,
        "path": f"household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}.2026",
        "message": message,
    }


def test_the_error_for_a_value_without_periods_says_so() -> None:
    error = MonthOnlyPeriodInput(
        name=RECLAIM_VARIABLE,
        path=f"household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}",
        names_a_period=False,
    )

    assert error.message == (
        f"Household variable `{RECLAIM_VARIABLE}` takes values for one calendar "
        "month at a time, written as YYYY-MM such as 2026-01, but "
        f"`household.benunits.{BENEFIT_UNIT}.{RECLAIM_VARIABLE}` gives a value "
        "without a month."
    )


@pytest.mark.parametrize(
    "household",
    [
        None,
        [],
        {"benunits": []},
        {"benunits": {BENEFIT_UNIT: []}},
        {"axes": [[{"name": RECLAIM_VARIABLE}]]},
    ],
)
def test_shapes_other_checks_report_are_left_to_them(household: object) -> None:
    """Shapes that aren't households or groups are the other checks' to report."""
    assert find_month_only_period_inputs(household) == []

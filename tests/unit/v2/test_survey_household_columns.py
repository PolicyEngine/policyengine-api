"""The survey household lists taken from a report run's two output files."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import pytest

from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputUnreadableError,
)
from policyengine_api.services.v2.stored_reports.survey_households.services import (
    survey_household_columns,
)
from tests.unit.v2.simulation_output_support import (
    FakeBucket,
    household_table,
    reform_household_table,
    simulation_output,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.stored_reports.survey_households.types import (
        SurveyHouseholdColumns,
    )


def columns_of(baseline: pd.DataFrame, reform: pd.DataFrame) -> SurveyHouseholdColumns:
    bucket = FakeBucket()
    return survey_household_columns(
        bucket.store(simulation_output(baseline)),
        bucket.store(simulation_output(reform)),
        download=bucket.download,
    )


def exact_values(column: pd.Series) -> list[float]:
    return [float(value) for value in column]


def test_the_lists_hold_both_sides_values_unrounded_in_one_household_order() -> None:
    baseline, reform = household_table(), reform_household_table()

    columns = columns_of(baseline, reform)

    assert columns.household_weight == exact_values(baseline["household_weight"])
    assert columns.household_count_people == [1, 3, 2, 4, 2, 5]
    assert columns.congressional_district_geoid == [601, 601, 4804, 4804, 3601, 200]
    assert columns.baseline_household_net_income == exact_values(
        baseline["household_net_income"]
    )
    assert columns.reform_household_net_income == exact_values(
        reform["household_net_income"]
    )


def test_whole_numbers_stored_as_decimals_are_read_as_whole_numbers() -> None:
    baseline = household_table(
        household_count_people=[1.0, 3.0, 2.0, 4.0, 2.0, 5.0],
        congressional_district_geoid=[601.0, 601.0, 4804.0, 4804.0, 3601.0, 200.0],
    )

    columns = columns_of(baseline, reform_household_table())

    assert columns.household_count_people == [1, 3, 2, 4, 2, 5]
    assert columns.congressional_district_geoid == [601, 601, 4804, 4804, 3601, 200]


def test_income_tenths_are_ranked_over_every_household_of_the_run() -> None:
    # A nationwide run is calculated in groups of states, and its file holds
    # each household's tenth inside its own group: here two groups of five.
    household_count = 10
    baseline = pd.DataFrame(
        {
            "household_id": range(household_count),
            "household_weight": [100.0] * household_count,
            "household_count_people": [1] * household_count,
            "congressional_district_geoid": [601] * household_count,
            "household_income_decile": [2, 4, 6, 8, 10] * 2,
            "household_net_income": [10_000.0 * (1 + n) for n in range(10)],
        }
    )

    columns = columns_of(baseline, baseline)

    assert columns.household_income_decile == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]


def test_income_tenths_count_people_and_give_negative_incomes_minus_one() -> None:
    # In order of baseline income, the people each household stands for are
    # 300.2, 1200.3, 0, 4001.8, 2402.1 and 4751 of 12655.4: 2.4%, 11.9%,
    # 11.9%, 43.5%, 62.5% and 100% of them have its income or less. The first
    # is negative.
    columns = columns_of(household_table(), reform_household_table())

    assert columns.household_income_decile == [2, 7, -1, 2, 5, 10]


@pytest.mark.parametrize(
    "household_ids",
    [
        pytest.param([2, 1, 3, 4, 5, 6], id="another order"),
        pytest.param([1, 2, 3, 4, 5, 7], id="another household"),
    ],
)
def test_files_that_list_other_households_are_refused(household_ids: list[int]) -> None:
    reform = reform_household_table(household_id=household_ids)

    with pytest.raises(SimulationOutputUnreadableError, match="same households"):
        columns_of(household_table(), reform)


def test_a_file_that_lists_fewer_households_is_refused() -> None:
    with pytest.raises(SimulationOutputUnreadableError, match="same households"):
        columns_of(household_table(), reform_household_table().iloc[:5])


@pytest.mark.parametrize("net_income", [None, float("inf")])
def test_a_household_without_a_number_is_refused(net_income: float | None) -> None:
    reform = reform_household_table(
        household_net_income=pd.Series(
            [net_income, 2.0, 3.0, 4.0, 5.0, 6.0], dtype="float64"
        )
    )

    with pytest.raises(SimulationOutputUnreadableError):
        columns_of(household_table(), reform)

"""The income tenth of each survey household."""

from __future__ import annotations

from microdf import (  # type: ignore[import-untyped]  # microdf ships no type information
    MicroSeries,
)

from policyengine_api.services.v2.stored_reports.survey_households.types import (
    StoredHouseholdColumns,
    SurveyHouseholdColumns,
)


def with_income_deciles(stored: StoredHouseholdColumns) -> SurveyHouseholdColumns:
    """Return the households with their tenth of baseline net income among them all.

    This is the US model's own rule for ``household_income_decile``: the
    person-weighted tenth, 1 to 10, and -1 when the income is negative. A
    nationwide run is calculated in groups of states, and its file holds
    tenths the model ranked inside each group, so they are ranked again here,
    as the simulation service's workers do before they total a report. A state
    run is calculated as one simulation of its state's households, so ranking
    them again gives each the tenth the model gave it.
    """
    net_incomes = stored.baseline_household_net_income
    weighted_incomes = MicroSeries(
        net_incomes,
        weights=[
            weight * people
            for weight, people in zip(
                stored.household_weight, stored.household_count_people, strict=True
            )
        ],
    )
    return SurveyHouseholdColumns(
        **stored.model_dump(),
        household_income_decile=[
            -1 if net_income < 0 else int(decile)
            for net_income, decile in zip(
                net_incomes, weighted_incomes.decile_rank(), strict=True
            )
        ],
    )

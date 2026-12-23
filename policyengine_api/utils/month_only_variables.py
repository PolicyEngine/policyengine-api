"""Variables a country model takes for one calendar month at a time.

policyengine-uk 3.12.3, which .py 6.28.10 pins, takes its nine Universal Credit
reclaim variables (``policyengine_uk.utils.uc_reclaim.RECLAIM_VARIABLES``) for
one calendar month at a time, written as YYYY-MM. Version 3.6.1 has the same
check; 3.5.4 doesn't. The model's
``preprocess_situation`` raises ValueError for any other period, even with
None, which only asks for a calculation, and for a value without periods,
which stands for the default period, a year. So API v1 refuses such values and
axes itself, as invalid inputs, and a full calculation doesn't add these
variables for the household's year.
"""

from __future__ import annotations

from dataclasses import dataclass

from policyengine_core import periods

# The simulation service's ``add_missing_variables`` leaves out the same set.
MONTH_ONLY_VARIABLES = frozenset(
    {
        "uc_first_reclaim_pre_benefit_cap",
        "uc_first_reclaim_supported",
        "uc_first_reclaim_surplus",
        "uc_reclaim_earnings",
        "uc_reclaim_maximum_amount",
        "uc_reclaim_minimum_income_floor",
        "uc_reclaim_stage",
        "uc_reclaim_unearned_income",
        "uc_reclaim_work_allowance",
    }
)
MONTH_REQUIREMENT = "one calendar month written as YYYY-MM, such as 2026-01"


def is_one_calendar_month(value: object) -> bool:
    """Whether ``value`` is a period policyengine-uk takes for a reclaim variable.

    That is one calendar month starting on the first, written as YYYY-MM, the
    way policyengine-core writes a month period.
    """
    if not isinstance(value, str):
        return False
    try:
        parsed = periods.period(value)
    except ValueError:
        return False
    return (
        parsed.unit == periods.MONTH
        and parsed.size == 1
        and parsed.start.day == 1
        and str(parsed) == value
    )


@dataclass(frozen=True)
class MonthOnlyPeriodInput:
    """One value of a month-only variable given for something other than a month.

    ``names_a_period`` is false for a value given without periods.
    """

    name: str
    path: str
    names_a_period: bool = True

    @property
    def message(self) -> str:
        """A one-sentence, user-facing description of the problem and where it is."""
        problem = (
            "names another period"
            if self.names_a_period
            else "gives a value without a month"
        )
        return (
            f"Household variable `{self.name}` takes values for one calendar month "
            "at a time, written as YYYY-MM such as 2026-01, but "
            f"`{self.path}` {problem}."
        )

    def to_dict(self) -> dict:
        """Return the JSON error entry, with the keys of an unrecognized input's."""
        return {
            "type": "household_period",
            "name": self.name,
            "path": self.path,
            "message": self.message,
        }


def find_month_only_period_inputs(household: object) -> list[MonthOnlyPeriodInput]:
    """Find month-only variables a household gives for anything but one month.

    Every entity group is read, whichever entity a variable belongs to: the
    input checks report a variable on the wrong entity separately. Households,
    groups and entities that aren't objects are left to the other checks, and
    so are axes, which the axis check reads.
    """
    if not isinstance(household, dict):
        return []
    errors: list[MonthOnlyPeriodInput] = []
    for entity_plural, entity_group in household.items():
        if entity_plural == "axes" or not isinstance(entity_group, dict):
            continue
        for entity_id, entity in entity_group.items():
            if not isinstance(entity, dict):
                continue
            for variable_name in entity:
                if variable_name not in MONTH_ONLY_VARIABLES:
                    continue
                values = entity[variable_name]
                path = f"household.{entity_plural}.{entity_id}.{variable_name}"
                if not isinstance(values, dict):
                    errors.append(
                        MonthOnlyPeriodInput(
                            name=variable_name, path=path, names_a_period=False
                        )
                    )
                    continue
                errors.extend(
                    MonthOnlyPeriodInput(name=variable_name, path=f"{path}.{period}")
                    for period in values
                    if not is_one_calendar_month(period)
                )
    return errors

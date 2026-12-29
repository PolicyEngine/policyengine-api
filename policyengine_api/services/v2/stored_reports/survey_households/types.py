"""The survey households a report run calculated, as lists in one household order.

A survey household is one record of the dataset the report calculates, with
a weight: the number of real households it stands for.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.services.v2.stored_reports.output_files.types import (
        SimulationOutputFile,
    )

# One number for each household. A list with a value that isn't one is refused
# at that value, rather than once for each household.
HouseholdValues = Annotated[list[FiniteFloat], Field(fail_fast=True)]
HouseholdWholeNumbers = Annotated[list[int], Field(fail_fast=True)]


class StoredHouseholdColumns(BaseModel):
    """The values the run's two output files hold, one list for each.

    ``congressional_district_geoid`` is the state's FIPS code times 100 plus
    the district's number.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    household_weight: HouseholdValues
    household_count_people: HouseholdWholeNumbers
    congressional_district_geoid: HouseholdWholeNumbers
    baseline_household_net_income: HouseholdValues
    reform_household_net_income: HouseholdValues


class SurveyHouseholdColumns(StoredHouseholdColumns):
    """The stored values, and each household's income tenth.

    ``household_income_decile`` is the household's person-weighted tenth of
    baseline net income among all the run's households, 1 to 10, and -1 when
    that income is negative.
    """

    household_income_decile: HouseholdWholeNumbers


@dataclass(frozen=True)
class SurveyHouseholdSource:
    """The succeeded report run whose households are read, and its two files."""

    report_id: UUID
    run_id: UUID
    year: int | None
    baseline_file: SimulationOutputFile
    reform_file: SimulationOutputFile


@dataclass(frozen=True)
class SurveyHouseholdsRead:
    """A report run's survey households.

    ``run_id`` is the report run's: for a budget window, its year's.
    """

    report_id: UUID
    run_id: UUID
    year: int | None
    households: SurveyHouseholdColumns

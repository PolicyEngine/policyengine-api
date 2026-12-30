"""HTTP response models of a report run's survey households."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import Field

from policyengine_api.fastapi_routes.v2.errors_support import (
    V2CodedErrorResponse,
    V2ErrorResponse,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    READ_RESPONSES,
    ReportSuccessResponse,
    StrictReportAPIModel,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    error_response,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.stored_reports.survey_households.types import (
        SurveyHouseholdsRead,
    )


class SurveyHouseholdsResult(StrictReportAPIModel):
    """The survey households a report run calculated, one list for each value.

    A survey household is one record of the dataset the report calculates,
    with a weight: the number of real households it stands for. Every list has
    ``household_count`` items and is in the same household order. ``run_id``
    is the report run the households are of: for a budget window, its year's.
    """

    report_id: UUID
    run_id: UUID
    year: int | None
    household_count: int
    household_weight: list[float]
    household_count_people: list[int] = Field(
        description="The number of people in each household."
    )
    congressional_district_geoid: list[int] = Field(
        description=(
            "Each household's congressional district: the state's FIPS code "
            "times 100, plus the district's number. A state's only district has "
            "number 0 here, and 01 in a report's district results. A value of 0 "
            "means that the dataset gives the household no district."
        )
    )
    household_income_decile: list[int] = Field(
        description=(
            "Each household's person-weighted tenth of baseline net income "
            "among the run's households, 1 to 10, and -1 when that income is "
            "negative. A state report's households are ranked among its "
            "state's."
        )
    )
    baseline_household_net_income: list[float]
    reform_household_net_income: list[float]


class SurveyHouseholdsResponse(ReportSuccessResponse[SurveyHouseholdsResult]):
    """Success response holding a report run's survey households."""


def survey_households_response(read: SurveyHouseholdsRead) -> SurveyHouseholdsResponse:
    """Return the answer holding the service's read."""
    households = read.households
    return SurveyHouseholdsResponse(
        result=SurveyHouseholdsResult(
            report_id=read.report_id,
            run_id=read.run_id,
            year=read.year,
            household_count=len(households.household_weight),
            **households.model_dump(),
        )
    )


SURVEY_HOUSEHOLD_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: READ_RESPONSES[401],
    403: READ_RESPONSES[403],
    404: READ_RESPONSES[404],
    409: {
        "model": V2CodedErrorResponse,
        "description": (
            "The run is pending, running or failed, or the report has no run "
            "(code report_run_not_succeeded)."
        ),
    },
    410: {
        "model": V2CodedErrorResponse,
        "description": (
            "The run's simulation output was not kept, as for runs before "
            "2026-11-11, or no longer exists (code simulation_output_gone). Run "
            "the report again to get its households."
        ),
    },
    422: {
        "model": V2CodedErrorResponse | V2ErrorResponse,
        "description": (
            "The report isn't a US nationwide or state economy report or a "
            "budget window of one, a budget window's year isn't named, or the "
            "run's simulation output lacks a value, which the message names (code "
            "survey_households_not_available). Or the request does not match "
            "the schema, or names a year of a report that isn't a budget window "
            "(no code)."
        ),
    },
    500: error_response(
        "The run's simulation output cannot be read, the window run read has no "
        "run for the year named, or the operation could not be completed."
    ),
    503: error_response(
        "The v2 database cannot be read, or the run's simulation output cannot be "
        "downloaded."
    ),
}

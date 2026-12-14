"""Strict HTTP response models for extra calculations of household report runs."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import JsonValue

from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorResponse,
    V2UnknownVariablesErrorResponse,
)
from policyengine_api.fastapi_routes.v2.household_calculations.response_models import (
    HouseholdCalculationOutputItem,
    HouseholdCalculationSuccessResponse,
    StrictHouseholdCalculationAPIModel,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.household_run_calculations.types import (
        HouseholdRunCalculationRead,
    )


class HouseholdRunCalculationItem(StrictHouseholdCalculationAPIModel):
    """One extra calculation of a side of a household report's run.

    It calculates ``variables`` (sorted, distinct names) for the side's
    stored household, policy, dynamic and year, on its run's versions:
    for the household as entered when ``axes`` is null, or varied along
    ``axes``, as ``/v2/household-calculations`` takes them. Read it again
    until ``status`` is ``succeeded`` or ``failed``. ``result`` is the
    calculated household once it has succeeded, with one value per period
    for each listed variable, or one list per period when varied along
    axes, and null otherwise; ``error_message`` says why it failed, as
    ``code: message``, and is null otherwise. ``completed_at`` is null until
    it has finished.
    """

    id: UUID
    status: Literal["pending", "running", "succeeded", "failed"]
    variables: list[str]
    axes: list[list[dict[str, JsonValue]]] | None
    result: HouseholdCalculationOutputItem | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_read(
        cls, read: HouseholdRunCalculationRead
    ) -> HouseholdRunCalculationItem:
        """Build the item from the service's read of the calculation."""
        return cls.model_validate(read)


class HouseholdRunCalculationResult(StrictHouseholdCalculationAPIModel):
    """Result holding one extra calculation in ``item``."""

    item: HouseholdRunCalculationItem


class HouseholdRunCalculationResponse(
    HouseholdCalculationSuccessResponse[HouseholdRunCalculationResult]
):
    """Success response holding one extra calculation."""


class HouseholdRunCalculationsCreatedResult(StrictHouseholdCalculationAPIModel):
    """Each side's extra calculation of a household report's run.

    ``reform`` is null for a report of the baseline alone. A report comparing
    a policy with itself names one calculation on both sides.
    """

    baseline: HouseholdRunCalculationItem
    reform: HouseholdRunCalculationItem | None


class HouseholdRunCalculationsCreatedResponse(
    HouseholdCalculationSuccessResponse[HouseholdRunCalculationsCreatedResult]
):
    """Success response holding each side's extra calculation."""


class HouseholdRunCalculationsUnreadableResponse(V2ErrorResponse):
    """The 502 answer when the calculations exist but can't be read back.

    The caller reads each with ``GET
    /v2/household-run-calculations/{id}`` rather than requesting them again.
    ``reform_calculation_id`` is null for a report of the baseline alone.
    """

    baseline_calculation_id: UUID
    reform_calculation_id: UUID | None


HOUSEHOLD_RUN_CALCULATION_READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V2ErrorResponse,
        "description": (
            "No extra calculation of that ID is of one of the country's household runs."
        ),
    },
    422: {
        "model": V2ErrorResponse,
        "description": "The request does not match the schema.",
    },
    500: {
        "model": V2ErrorResponse,
        "description": (
            "A succeeded calculation's stored result cannot be read, or the "
            "read failed unexpectedly."
        ),
    },
    503: {
        "model": V2ErrorResponse,
        "description": "The v2 database is not configured or cannot be read.",
    },
}
HOUSEHOLD_RUN_CALCULATIONS_CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V2ErrorResponse,
        "description": (
            "No report has this ID in this country, or the report has no run "
            "of that ID."
        ),
    },
    409: {
        "model": V2ErrorResponse,
        "description": (
            "The run failed, or the simulation service will not calculate it "
            "now: the run calculated on other versions than this API is "
            "deployed with (report_run_not_current), or the stored report lacks "
            "a row its runs calculate on (rerun_not_supported). Run the report "
            "again, then request the calculations of its new run. Nothing was "
            "started."
        ),
    },
    413: {
        "model": V2ErrorResponse,
        "description": "The request body exceeds 1 MiB.",
    },
    422: {
        "model": V2UnknownVariablesErrorResponse | V2ErrorResponse,
        "description": (
            "The request does not match the schema (such as an empty list of "
            "variables, one naming a variable twice, or axes of one group with "
            "different point counts); the report is not a household report; "
            "the country has no household calculations; the list names "
            "variables the running catalog version does not have (code "
            "unknown_variables, which names them); or the simulation service "
            "cannot calculate the stored household or policies, with its code "
            "and reason."
        ),
    },
    502: {
        "model": V2ErrorResponse | HouseholdRunCalculationsUnreadableResponse,
        "description": (
            "The simulation service may have created the calculations, but its "
            "answer does not say so: its answer was lost, a proxy answered in "
            "its place, it failed (500), or it answered in a shape or status "
            "API v1 does not expect. Request the same calculations "
            "again: an identical request finds those it created. Or it created "
            "them, but they cannot be read back: the answer names each, to read "
            "with GET /v2/household-run-calculations/{id}."
        ),
    },
    503: {
        "model": V2ErrorResponse,
        "description": (
            "The simulation service is not configured or unavailable, and "
            "started nothing; or the v2 database is not configured or cannot "
            "be read."
        ),
    },
}

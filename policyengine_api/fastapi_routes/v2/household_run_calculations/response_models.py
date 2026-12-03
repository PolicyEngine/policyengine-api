"""Strict HTTP response models for extra calculations of household report runs."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import JsonValue

from policyengine_api.fastapi_routes.v2.errors_support import V2ErrorResponse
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

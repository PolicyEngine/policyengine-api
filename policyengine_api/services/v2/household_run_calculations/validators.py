"""Checks of the extra calculations of household report runs that API v1 reads."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import ValidationError

from policyengine_api.data.v2.models import SimulationStatus
from policyengine_api.services.v2.household_calculations.types import (
    StoredExecutionResult,
)

if TYPE_CHECKING:
    from uuid import UUID

    from policyengine_api.data.v2.models import HouseholdRunCalculation
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationOutput,
    )


class HouseholdRunCalculationNotFoundError(LookupError):
    """No extra calculation of that ID is of one of the country's runs."""


class HouseholdRunCalculationStorageError(RuntimeError):
    """The database could not be read."""


class HouseholdRunCalculationResultUnreadableError(RuntimeError):
    """A succeeded calculation's stored result is not a readable result document."""


def require_calculation(
    calculation: HouseholdRunCalculation | None, *, calculation_id: UUID
) -> HouseholdRunCalculation:
    """Return the calculation, or raise HouseholdRunCalculationNotFoundError."""
    if calculation is None:
        msg = f"Household run calculation {calculation_id} not found."
        raise HouseholdRunCalculationNotFoundError(msg)
    return calculation


def calculated_household(
    calculation: HouseholdRunCalculation,
) -> HouseholdCalculationOutput | None:
    """Return a succeeded calculation's household; None for any other status.

    A succeeded calculation holds the household function's version 1 result
    document, as a household job does; raise
    HouseholdRunCalculationResultUnreadableError when it does not.
    """
    if calculation.status is not SimulationStatus.SUCCEEDED:
        return None
    try:
        document = StoredExecutionResult.model_validate(calculation.result)
    except ValidationError as error:
        msg = f"Household run calculation {calculation.id} has an unreadable result."
        raise HouseholdRunCalculationResultUnreadableError(msg) from error
    return document.calculation_output()

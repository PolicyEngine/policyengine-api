"""Turn stored extra calculations of household report runs into reads."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.services.v2.household_run_calculations.types import (
    HouseholdRunCalculationRead,
)

if TYPE_CHECKING:
    from policyengine_api.data.v2.models import HouseholdRunCalculation
    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationOutput,
    )


def household_run_calculation_read(
    calculation: HouseholdRunCalculation, result: HouseholdCalculationOutput | None
) -> HouseholdRunCalculationRead:
    """Return the calculation, with ``result``, its calculated household, if read."""
    return HouseholdRunCalculationRead(
        id=calculation.id,
        status=calculation.status.value,
        variables=tuple(calculation.variables),
        axes=calculation.axes,
        result=result,
        error_message=calculation.error_message,
        created_at=calculation.created_at,
        completed_at=calculation.completed_at,
    )

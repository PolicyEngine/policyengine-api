"""Framework-independent data exchanged by the household run calculation layers.

An extra calculation of a household report's run calculates more of one
side's simulation run than the run did: the variables it lists, for the
household as entered or varied along axes. The simulation service inserts
it in ``household_run_calculations`` and its household function completes
it; API v1 reads it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from policyengine_api.services.v2.household_calculations.types import (
        HouseholdCalculationOutput,
    )

# A calculation's status, as household_run_calculations stores it.
HouseholdRunCalculationStatus = Literal["pending", "running", "succeeded", "failed"]


@dataclass(frozen=True)
class HouseholdRunCalculationRead:
    """One extra calculation of a household simulation run.

    ``variables`` are the sorted, distinct names it calculates and ``axes``
    the variation, as ``/v2/household-calculations`` takes axes, or None for
    the household as entered. ``result`` is the calculated household once it
    has succeeded, with one value per period, or one list per period when
    varied along axes; ``error_message`` says why it failed, as
    ``code: message``. ``completed_at`` is set once it has finished.
    """

    id: UUID
    status: HouseholdRunCalculationStatus
    variables: tuple[str, ...]
    axes: list[Any] | None
    result: HouseholdCalculationOutput | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True)
class HouseholdRunCalculationsRead:
    """Each side's extra calculation of a household report run, as requested.

    ``reform`` is None for a report of the baseline alone. A report comparing
    a policy with itself has one calculation on both sides.
    """

    baseline: HouseholdRunCalculationRead
    reform: HouseholdRunCalculationRead | None

"""Strict HTTP request model for extra calculations of household report runs."""

from __future__ import annotations

from policyengine_api.services.v2.household_calculations.types import (
    AxisGroups,
    NonEmptyVariableNames,
    StrictCalculationModel,
)


class HouseholdRunCalculationsRequest(StrictCalculationModel):
    """The variables to calculate on each side of a household report's run.

    ``variables`` lists 1 to 10,000 distinct names of 1 to 255 characters,
    each a variable of the running catalog version. ``axes`` varies the
    stored household's inputs across points, as ``/v2/household-calculations``
    takes axes for a stored household: the axes of one group vary together,
    so they share one point count, and the groups form a grid of at most
    10,000 points. Without ``axes``, or with null, the household is
    calculated as stored. No other field is accepted.
    """

    variables: NonEmptyVariableNames
    axes: AxisGroups | None = None

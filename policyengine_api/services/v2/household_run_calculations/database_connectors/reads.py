"""Database reads of extra calculations of household report runs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import col, select

from policyengine_api.data.v2.models import (
    HouseholdRunCalculation,
    Simulation,
    TaxBenefitModel,
    TaxBenefitModelVersion,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session


def read_household_run_calculation(
    session: Session, *, country_id: str, calculation_id: UUID
) -> HouseholdRunCalculation | None:
    """Return the calculation if its simulation is of the country's model, in one query.

    A calculation has no country column: its simulation's catalog version's
    model is the country's (``policyengine-<country>``), as for a stored
    simulation.
    """
    statement = (
        select(HouseholdRunCalculation)
        .join(Simulation, col(Simulation.id) == HouseholdRunCalculation.simulation_id)
        .join(
            TaxBenefitModelVersion,
            col(TaxBenefitModelVersion.id) == Simulation.tax_benefit_model_version_id,
        )
        .join(
            TaxBenefitModel, col(TaxBenefitModel.id) == TaxBenefitModelVersion.model_id
        )
        .where(
            col(HouseholdRunCalculation.id) == calculation_id,
            col(TaxBenefitModel.name) == f"policyengine-{country_id}",
        )
    )
    return session.exec(statement).one_or_none()

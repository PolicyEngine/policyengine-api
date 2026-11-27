"""Reads of saved records holding only a v1 reference, for the migration.

Each read selects one kind's rows that hold a v1 reference and no
detailed-save reference, in the given countries and, optionally, of the
given owners, oldest first, up to ``limit`` rows (all without one).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Household,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserSimulationAssociation,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlalchemy.sql import Select
    from sqlmodel import Session


def _pending(
    statement: Select[Any],
    model: type[Any],
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> Select[Any]:
    statement = statement.where(col(model.country_id).in_(list(country_ids)))
    if user_ids is not None:
        statement = statement.where(col(model.user_id).in_(list(user_ids)))
    return statement.order_by(col(model.created_at), col(model.id)).limit(limit)


def read_saved_reforms_holding_only_v1_policies(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserPolicy]:
    """Return saved reforms with a v1 policy and no detailed-save policy."""
    statement = select(UserPolicy).where(
        col(UserPolicy.policy_id).is_(None),
        col(UserPolicy.legacy_policy_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserPolicy,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_reports_holding_only_v1_reports(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserReportAssociation]:
    """Return saved reports with a v1 report output and no detailed-save report."""
    statement = select(UserReportAssociation).where(
        col(UserReportAssociation.report_id).is_(None),
        col(UserReportAssociation.legacy_report_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserReportAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_households_holding_only_v1_households(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserHouseholdAssociation]:
    """Return saved households with a v1 household and no detailed-save household."""
    statement = select(UserHouseholdAssociation).where(
        col(UserHouseholdAssociation.household_id).is_(None),
        col(UserHouseholdAssociation.legacy_household_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserHouseholdAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_saved_simulations_holding_only_v1_simulations(
    session: Session,
    *,
    country_ids: Sequence[str],
    user_ids: Sequence[UUID] | None,
    limit: int | None,
) -> list[UserSimulationAssociation]:
    """Return saved simulations with a v1 simulation and no detailed-save one."""
    statement = select(UserSimulationAssociation).where(
        col(UserSimulationAssociation.simulation_id).is_(None),
        col(UserSimulationAssociation.legacy_simulation_id).is_not(None),
    )
    return list(
        session.scalars(
            _pending(
                statement,
                UserSimulationAssociation,
                country_ids=country_ids,
                user_ids=user_ids,
                limit=limit,
            )
        )
    )


def read_household_default_year(session: Session, household_id: UUID) -> int | None:
    """Return the year a stored household calculates, or None without one."""
    return session.scalar(
        select(col(Household.default_year)).where(col(Household.id) == household_id)
    )

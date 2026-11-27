"""Updates that give saved records their detailed-save reference.

Each sets the reference only on a row that still holds its v1 reference and
no detailed-save reference, and keeps the v1 reference: a row holding both
is the record that it was migrated. Each returns whether it changed the row;
a row a user deleted or repointed meanwhile is left as it is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import update
from sqlmodel import col

from policyengine_api.data.v2.models import (
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session


def set_saved_reform_policy(
    session: Session, *, row_id: UUID, legacy_policy_id: int, policy_id: UUID
) -> bool:
    """Point a saved reform holding only ``legacy_policy_id`` at ``policy_id``."""
    changed = session.execute(
        update(UserPolicy)
        .where(
            col(UserPolicy.id) == row_id,
            col(UserPolicy.policy_id).is_(None),
            col(UserPolicy.legacy_policy_id) == legacy_policy_id,
        )
        .values(policy_id=policy_id)
        .returning(col(UserPolicy.id))
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    return changed is not None


def set_saved_report_report(
    session: Session, *, row_id: UUID, legacy_report_id: int, report_id: UUID
) -> bool:
    """Point a saved report holding only ``legacy_report_id`` at ``report_id``."""
    changed = session.execute(
        update(UserReportAssociation)
        .where(
            col(UserReportAssociation.id) == row_id,
            col(UserReportAssociation.report_id).is_(None),
            col(UserReportAssociation.legacy_report_id) == legacy_report_id,
        )
        .values(report_id=report_id)
        .returning(col(UserReportAssociation.id))
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    return changed is not None


def set_saved_household_household(
    session: Session, *, row_id: UUID, legacy_household_id: int, household_id: UUID
) -> bool:
    """Point a saved household holding only its v1 household at ``household_id``."""
    changed = session.execute(
        update(UserHouseholdAssociation)
        .where(
            col(UserHouseholdAssociation.id) == row_id,
            col(UserHouseholdAssociation.household_id).is_(None),
            col(UserHouseholdAssociation.legacy_household_id) == legacy_household_id,
        )
        .values(household_id=household_id)
        .returning(col(UserHouseholdAssociation.id))
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    return changed is not None

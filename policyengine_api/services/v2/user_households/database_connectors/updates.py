"""Database updates for mutable v2 user-household association fields."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.data.v2.models.base import utc_now

if TYPE_CHECKING:
    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserHouseholdAssociation
    from policyengine_api.services.v2.user_households.types import (
        UserHouseholdUpdateInput,
    )


def update_user_household(
    session: Session,
    association: UserHouseholdAssociation,
    association_input: UserHouseholdUpdateInput,
) -> UserHouseholdAssociation:
    """Apply the supplied fields, bump ``updated_at`` and return the row.

    A supplied ``household_id`` also clears the row's v1 household reference.
    """
    for field_name, value in association_input.model_dump(exclude_unset=True).items():
        setattr(association, field_name, value)
    if association_input.household_id is not None:
        association.legacy_household_id = None
    association.updated_at = utc_now()
    session.add(association)
    session.flush()
    session.refresh(association)
    return association

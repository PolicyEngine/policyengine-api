"""Database inserts of the user-report household links."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col

from policyengine_api.data.v2.models import UserReportUserHousehold
from policyengine_api.data.v2.models.base import utc_now

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.services.v2.user_report_households.types import (
        UserReportHouseholdToStore,
    )


def create_link_row(session: Session, link: UserReportHouseholdToStore) -> UUID | None:
    """Insert the link and return its ID, or None when it is already stored.

    A link of the same user-report association, user-household association
    and year, stored by a concurrent request, keeps its row (``ON CONFLICT
    ON CONSTRAINT uq_user_report_user_households_link DO NOTHING``).
    """
    created_at = utc_now()
    statement = (
        insert(UserReportUserHousehold)
        .values(
            id=uuid4(),
            user_report_id=link.user_report_id,
            user_household_id=link.user_household_id,
            user_id=link.user_id,
            country_id=link.country_id,
            year=link.year,
            report_id=link.report_id,
            current_report_run_id=link.current_run_id,
            created_at=created_at,
            updated_at=created_at,
        )
        .on_conflict_do_nothing(constraint="uq_user_report_user_households_link")
        .returning(col(UserReportUserHousehold.id))
    )
    return session.scalars(statement).one_or_none()

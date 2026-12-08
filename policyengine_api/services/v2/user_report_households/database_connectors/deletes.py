"""Database deletes of the user-report household links."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportUserHousehold


def delete_link_row(session: Session, link: UserReportUserHousehold) -> None:
    """Delete the link; its associations, household, report and runs stay."""
    session.delete(link)
    session.flush()

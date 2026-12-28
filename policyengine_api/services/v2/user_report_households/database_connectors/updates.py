"""Database updates of the user-report household links."""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyengine_api.data.v2.models.base import utc_now

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import UserReportUserHousehold


def update_link_current_run(
    session: Session, link: UserReportUserHousehold, *, current_run_id: UUID
) -> UserReportUserHousehold:
    """Set the run of the link's household report the link shows; return the row."""
    link.current_report_run_id = current_run_id
    link.updated_at = utc_now()
    session.add(link)
    session.flush()
    session.refresh(link)
    return link


def move_link_row(
    session: Session,
    link: UserReportUserHousehold,
    *,
    year: int,
    report_id: UUID,
    current_run_id: UUID,
) -> UserReportUserHousehold:
    """Point the link at another household report, its year and the run it shows.

    Return the row.
    """
    link.year = year
    link.report_id = report_id
    link.current_report_run_id = current_run_id
    link.updated_at = utc_now()
    session.add(link)
    session.flush()
    return link

"""Database inserts for published reports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from policyengine_api.data.v2.models import PublishedReport

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session


def create_publication(
    session: Session,
    *,
    user_report_id: UUID,
    report_id: UUID,
    values: dict[str, Any],
    published_at: datetime,
) -> PublishedReport:
    """Insert the saved report's published report, with ``values`` as its columns.

    ``values`` holds its slug, its fields and the run it shows.
    """
    publication = PublishedReport(
        user_report_id=user_report_id,
        report_id=report_id,
        created_at=published_at,
        updated_at=published_at,
        **values,
    )
    session.add(publication)
    session.flush()
    return publication

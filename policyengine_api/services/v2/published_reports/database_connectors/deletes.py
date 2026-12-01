"""Database deletes for published reports."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete
from sqlmodel import col

from policyengine_api.data.v2.models import (
    PublishedReportImage,
    PublishedReportVersion,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import PublishedReport


def delete_publication(session: Session, publication: PublishedReport) -> None:
    """Delete the published report's card image and versions, then the report.

    Their foreign keys would delete them with it; deleting them first leaves
    none behind where foreign keys aren't enforced.
    """
    session.execute(
        delete(PublishedReportImage).where(
            col(PublishedReportImage.user_report_id) == publication.user_report_id
        )
    )
    session.execute(
        delete(PublishedReportVersion).where(
            col(PublishedReportVersion.user_report_id) == publication.user_report_id
        )
    )
    session.delete(publication)
    session.flush()


def delete_publication_image(session: Session, *, user_report_id: UUID) -> None:
    """Delete the published report's card image by its key, without reading it."""
    session.execute(
        delete(PublishedReportImage).where(
            col(PublishedReportImage.user_report_id) == user_report_id
        )
    )

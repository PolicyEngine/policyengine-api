"""Database updates for published reports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import update
from sqlmodel import col

from policyengine_api.data.v2.models import PublishedReportImage

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session

    from policyengine_api.data.v2.models import PublishedReport
    from policyengine_api.services.v2.published_reports.types import (
        PublishedImageFile,
    )


def update_publication(
    session: Session,
    publication: PublishedReport,
    *,
    values: dict[str, Any],
    updated_at: datetime,
) -> PublishedReport:
    """Set ``values`` on the published report, changed at ``updated_at``."""
    for name, value in values.items():
        setattr(publication, name, value)
    publication.updated_at = updated_at
    session.add(publication)
    session.flush()
    return publication


def update_publication_image(
    session: Session,
    *,
    user_report_id: UUID,
    image: PublishedImageFile,
    updated_at: datetime,
) -> None:
    """Replace the published report's card image with ``image``, at ``updated_at``.

    The stored image is replaced by its key, without reading its bytes.
    """
    session.execute(
        update(PublishedReportImage)
        .where(col(PublishedReportImage.user_report_id) == user_report_id)
        .values(
            media_type=image.media_type,
            sha256=image.sha256,
            data=image.data,
            updated_at=updated_at,
        )
    )

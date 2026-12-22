"""Database updates for published reports."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import update
from sqlmodel import col

from policyengine_api.data.v2.models import PublishedReport

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlmodel import Session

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
    """Set ``values`` on the published report, changed at ``updated_at``.

    A JSON column takes a new list: SQLAlchemy doesn't notice a change inside
    the stored one. A value of None sets its column to null: an edit sends
    one only for ``image_credit``, to remove the card image's credit.
    """
    for name, value in values.items():
        setattr(publication, name, value)
    publication.updated_at = updated_at
    session.add(publication)
    session.flush()
    return publication


def set_publication_image(
    session: Session,
    *,
    user_report_id: UUID,
    image: PublishedImageFile | None,
    updated_at: datetime,
) -> None:
    """Store ``image`` as the published report's card image, or remove it with None.

    The page last changed at ``updated_at``. The stored image is replaced by
    its page's key, without reading its bytes.
    """
    session.execute(
        update(PublishedReport)
        .where(col(PublishedReport.user_report_id) == user_report_id)
        .values(
            image_media_type=None if image is None else image.media_type,
            image_sha256=None if image is None else image.sha256,
            image_data=None if image is None else image.data,
            updated_at=updated_at,
        )
    )

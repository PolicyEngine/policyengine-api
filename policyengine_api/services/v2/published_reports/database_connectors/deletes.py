"""Database deletes for published reports."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlmodel import Session

    from policyengine_api.data.v2.models import PublishedReport


def delete_publication(session: Session, publication: PublishedReport) -> None:
    """Delete the published report, whose row holds its slugs, runs and card image."""
    session.delete(publication)
    session.flush()

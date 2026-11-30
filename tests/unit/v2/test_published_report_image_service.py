"""Published reports' card images, on SQLite's copy of the schema.

A published report has at most one card image, which goes with the page:
withdrawing the page deletes it. SQLite doesn't enforce the foreign key that
deletes it on PostgreSQL, so the withdrawal deletes it itself.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest

from policyengine_api.data.v2.models import PublishedReportImage
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
)
from tests.fixtures.database_sessions import sqlite_v2_sessions
from tests.unit.v2.published_report_support import (
    publication_body,
    published_report_service,
    store_report_run,
    store_saved_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def test_withdrawing_deletes_the_card_image(sessions) -> None:
    with sessions.begin() as session:
        saved = store_saved_report(session)
        assert saved.report_id is not None
        run_id = store_report_run(session, saved.report_id)
    service = published_report_service(sessions)
    service.publish_report(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
        publication_input=PublicationCreateInput.model_validate(
            publication_body(run_id)
        ),
    )
    with sessions.begin() as session:
        session.add(
            PublishedReportImage(
                user_report_id=saved.user_report_id,
                media_type="image/png",
                sha256=hashlib.sha256(PNG_BYTES).hexdigest(),
                data=PNG_BYTES,
            )
        )

    service.withdraw_publication(
        principal=saved.principal,
        country_id="us",
        user_report_id=saved.user_report_id,
    )

    with sessions() as session:
        assert session.get(PublishedReportImage, saved.user_report_id) is None

"""Check the revision that gives a published report's picture a credit, on Postgres.

Revision 05a689b9d2c7, on e68f33aa9851 (E9 · 2a), adds two columns to
``published_reports``: ``image_credit``, at most 300 characters or null, and
``hide_header_image``, not null with a server default of false. A page stored
before it reads no credit, with its picture at the top of the page. The
downgrade drops both columns.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import grant_declared_v2_privileges
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, schema_shape
from tests.integration.simulation_rows import add_row, stored_table_class
from tests.integration.stored_report_rows import (
    STARTED_AT,
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.integration.user_report_run_support import CURRENT_VERSIONS

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session


# The revision before it: the parameters' period.
PREVIOUS_REVISION = "e68f33aa9851"
IMAGE_CREDIT_REVISION = "05a689b9d2c7"
PUBLISHED_REPORTS = "published_reports"


def _require_the_revision() -> None:
    """Fail before touching the database when the revision isn't in the chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert IMAGE_CREDIT_REVISION in {
        script.revision for script in scripts.walk_revisions()
    }


@pytest.fixture
def sessions(
    v2_owner_sessions: sessionmaker[Session],
    disposable_v2_database_url: str,
) -> Iterator[sessionmaker[Session]]:
    """Yield the database owner's Session factories; leave the schema at head."""
    _require_the_revision()
    command.upgrade(alembic_v2_config(), "head")
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(alembic_v2_config(), "head")
        # Put back every declared grant after a test's downgrade.
        grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(),
        )


def _build_parent_schema(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Build the parent revision from the base, without this revision's downgrade."""
    config = alembic_v2_config()
    command.downgrade(config, "base")
    command.upgrade(config, PREVIOUS_REVISION)
    return schema_shape(sessions)


@pytest.fixture
def stored_page_rows(sessions: sessionmaker[Session]) -> Iterator[dict[str, Any]]:
    """Store a team report with a succeeded run; yield the columns of its page."""
    user_report_id = uuid4()
    with sessions.begin() as session:
        catalog = store_catalog(session, "us")
        report = store_report(session, catalog)
        run_id: UUID = store_report_run(
            session,
            catalog,
            report,
            RunSettings(
                versions=CURRENT_VERSIONS, status="succeeded", created_at=STARTED_AT
            ),
        ).report_run_id
        add_row(
            session,
            UserReportAssociation,
            id=user_report_id,
            user_id=None,
            created_by_client_id="AllowedServerClient0000000000001",
            country_id="us",
            report_id=report.report_id,
        )
    yield {
        "user_report_id": user_report_id,
        "report_id": report.report_id,
        "report_run_id": run_id,
        "slug": "child-tax-credit",
        "earlier_slugs": [],
        "run_published_at": STARTED_AT,
        "earlier_runs": [],
        "summary": "What a larger child tax credit costs.",
        "author_ids": ["nikhil-woodruff"],
        "tags": [],
        "content": [],
    }
    with sessions.begin() as session:
        session.execute(
            delete(UserReportAssociation).where(
                col(UserReportAssociation.id) == user_report_id
            )
        )
        delete_catalog(session, catalog)


def test_the_revision_adds_the_credit_and_the_setting_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert (
        scripts.get_revision(IMAGE_CREDIT_REVISION).down_revision == PREVIOUS_REVISION
    )
    config = alembic_v2_config()
    parent = _build_parent_schema(sessions)
    command.upgrade(config, IMAGE_CREDIT_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)

    before, after = parent[PUBLISHED_REPORTS], revision[PUBLISHED_REPORTS]
    assert {
        name: shape for name, shape in revision.items() if name != PUBLISHED_REPORTS
    } == {name: shape for name, shape in parent.items() if name != PUBLISHED_REPORTS}
    assert after == {
        **before,
        "columns": {
            **before["columns"],
            "image_credit": ("VARCHAR(300)", True, None),
            "hide_header_image": ("BOOLEAN", False, "false"),
        },
    }
    assert downgraded == parent


def test_a_page_stored_before_the_revision_has_no_credit_and_its_picture_on_top(
    sessions: sessionmaker[Session], stored_page_rows: dict[str, Any]
) -> None:
    config = alembic_v2_config()
    command.downgrade(config, PREVIOUS_REVISION)
    with sessions.begin() as session:
        add_row(
            session, stored_table_class(session, PUBLISHED_REPORTS), **stored_page_rows
        )
    try:
        command.upgrade(config, IMAGE_CREDIT_REVISION)

        with sessions() as session:
            pages = stored_table_class(session, PUBLISHED_REPORTS)
            stored = session.execute(
                select(pages.image_credit, pages.hide_header_image).where(
                    pages.user_report_id == stored_page_rows["user_report_id"]
                )
            ).one()
        assert tuple(stored) == (None, False)
    finally:
        with sessions.begin() as session:
            session.execute(delete(stored_table_class(session, PUBLISHED_REPORTS)))

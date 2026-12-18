"""Check the revision that keeps published reports in one table, on Postgres.

Revision a514e1cb44b1, on 915fb5a82eb3 (E9 · 1), gives ``published_reports``
the page's slug, the run it shows, its earlier slugs and runs, and its card
image, and drops ``published_report_versions`` and
``published_report_images``. It moves no row: the upgrade and the downgrade
each stop, changing nothing, while ``published_reports`` holds one. The
downgrade creates both tables again, empty, and drops the columns.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, func, select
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

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: who chooses a user-report association's runs.
PREVIOUS_REVISION = "915fb5a82eb3"
ONE_TABLE_REVISION = "a514e1cb44b1"
PUBLISHED_REPORTS = "published_reports"
DROPPED_TABLES = {"published_report_versions", "published_report_images"}
REFUSAL = "published_reports holds 1 published report"


def _require_the_revision() -> None:
    """Fail before touching the database when the revision isn't in the chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert ONE_TABLE_REVISION in {
        script.revision for script in scripts.walk_revisions()
    }


@pytest.fixture
def sessions(
    v2_owner_sessions: sessionmaker[Session],
    managed_v2_roles: ManagedV2Roles,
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
            declared_privileges(managed_v2_roles.deployment_environment),
        )


def _build_parent_schema(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Build the parent revision from the base, without this revision's downgrade."""
    config = alembic_v2_config()
    command.downgrade(config, "base")
    command.upgrade(config, PREVIOUS_REVISION)
    return schema_shape(sessions)


def _page_count(sessions: sessionmaker[Session]) -> int:
    with sessions() as session:
        pages = stored_table_class(session, PUBLISHED_REPORTS)
        return int(session.scalar(select(func.count()).select_from(pages)) or 0)


@pytest.fixture
def stored_page(sessions: sessionmaker[Session]) -> Iterator[dict[str, Any]]:
    """Store a team report with a succeeded run; yield the values of its page."""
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


def test_the_revision_keeps_published_reports_in_one_table_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert scripts.get_revision(ONE_TABLE_REVISION).down_revision == PREVIOUS_REVISION
    config = alembic_v2_config()
    parent = _build_parent_schema(sessions)
    command.upgrade(config, ONE_TABLE_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)

    assert set(parent) - set(revision) == DROPPED_TABLES
    assert set(revision) <= set(parent)
    before, after = parent[PUBLISHED_REPORTS], revision[PUBLISHED_REPORTS]
    assert {
        name: shape for name, shape in revision.items() if name != PUBLISHED_REPORTS
    } == {
        name: shape
        for name, shape in parent.items()
        if name not in {PUBLISHED_REPORTS, *DROPPED_TABLES}
    }
    assert after["columns"] == {
        **before["columns"],
        "slug": ("VARCHAR(100)", False, None),
        "earlier_slugs": ("JSONB", False, None),
        "report_run_id": ("UUID", True, None),
        "budget_window_run_id": ("UUID", True, None),
        "run_published_at": ("TIMESTAMP WITH TIME ZONE", False, None),
        "earlier_runs": ("JSONB", False, None),
        "image_media_type": ("VARCHAR(16)", True, None),
        "image_sha256": ("VARCHAR(64)", True, None),
        "image_data": ("BYTEA", True, None),
    }
    assert after["foreign_keys"] == {
        **before["foreign_keys"],
        "fk_published_reports_report_run": (
            ("report_run_id", "report_id"),
            "report_runs",
            ("id", "report_id"),
            "RESTRICT",
            None,
        ),
        "fk_published_reports_budget_window_run": (
            ("budget_window_run_id", "report_id"),
            "budget_window_runs",
            ("id", "report_id"),
            "RESTRICT",
            None,
        ),
    }
    assert after["unique_constraints"] == {
        **before["unique_constraints"],
        "uq_published_reports_slug": ("slug",),
    }
    assert after["indexes"] == {
        **before["indexes"],
        "ix_published_reports_report_run_id": (("report_run_id",), False, None),
        "ix_published_reports_budget_window_run_id": (
            ("budget_window_run_id",),
            False,
            None,
        ),
    }
    assert before["checks"] == {}
    assert set(after["checks"]) == {
        "ck_published_reports_one_run",
        "ck_published_reports_image_whole",
        "ck_published_reports_image_media_type",
        "ck_published_reports_image_sha256",
        "ck_published_reports_image_size",
    }
    # Read back whole: a later revision's downgrade is generated from these.
    assert after["checks"]["ck_published_reports_one_run"] == (
        "report_run_id IS NOT NULL AND budget_window_run_id IS NULL "
        "OR report_run_id IS NULL AND budget_window_run_id IS NOT NULL"
    )
    assert after["checks"]["ck_published_reports_image_whole"] == (
        "image_media_type IS NOT NULL AND image_sha256 IS NOT NULL "
        "AND image_data IS NOT NULL OR image_media_type IS NULL "
        "AND image_sha256 IS NULL AND image_data IS NULL"
    )
    # Created again from what PostgreSQL printed, the image type check allows
    # the same three types and is printed in another form.
    media_types = ("image/png", "image/jpeg", "image/webp")
    printed_types = [f"'{media_type}'::character varying" for media_type in media_types]
    created_first, created_again = (
        schema["published_report_images"]["checks"].pop(
            "ck_published_report_images_media_type"
        )
        for schema in (parent, downgraded)
    )
    assert created_first == (
        f"media_type::text = ANY (ARRAY[{', '.join(printed_types)}]::text[])"
    )
    assert created_again == (
        "media_type::text = ANY "
        f"(ARRAY[{', '.join(f'{printed}::text' for printed in printed_types)}])"
    )
    assert downgraded == parent


def test_the_upgrade_stops_while_a_page_is_stored(
    sessions: sessionmaker[Session], stored_page: dict[str, Any]
) -> None:
    """No page's run or picture is moved, so a stored page is never dropped."""
    config = alembic_v2_config()
    command.downgrade(config, PREVIOUS_REVISION)
    parent = schema_shape(sessions)
    with sessions.begin() as session:
        page = {
            name: value
            for name, value in stored_page.items()
            if name != "report_run_id"
        }
        add_row(session, stored_table_class(session, PUBLISHED_REPORTS), **page)
        add_row(
            session,
            stored_table_class(session, "published_report_versions"),
            id=uuid4(),
            user_report_id=stored_page["user_report_id"],
            report_run_id=stored_page["report_run_id"],
        )
    try:
        with pytest.raises(RuntimeError, match=REFUSAL):
            command.upgrade(config, ONE_TABLE_REVISION)

        assert schema_shape(sessions) == parent
        assert _page_count(sessions) == 1
    finally:
        with sessions.begin() as session:
            for table_name in ("published_report_versions", PUBLISHED_REPORTS):
                session.execute(delete(stored_table_class(session, table_name)))


def test_the_downgrade_stops_while_a_page_is_stored(
    sessions: sessionmaker[Session], stored_page: dict[str, Any]
) -> None:
    config = alembic_v2_config()
    at_head = schema_shape(sessions)
    with sessions.begin() as session:
        pages = stored_table_class(session, PUBLISHED_REPORTS)
        add_row(
            session,
            pages,
            **stored_page,
            slug="child-tax-credit",
            earlier_slugs=[],
            run_published_at=STARTED_AT,
            earlier_runs=[],
        )
    try:
        with pytest.raises(RuntimeError, match=REFUSAL):
            command.downgrade(config, PREVIOUS_REVISION)

        assert schema_shape(sessions) == at_head
        assert _page_count(sessions) == 1
    finally:
        with sessions.begin() as session:
            session.execute(delete(stored_table_class(session, PUBLISHED_REPORTS)))

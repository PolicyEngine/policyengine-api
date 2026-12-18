"""Check the revision that adds published reports' card images, on disposable Postgres.

Revision 50430a2da57f, on b2d498bf5fa3, adds ``published_report_images``: at
most one card image per published report, deleted with the page. Its
downgrade drops the table with its rows. A later revision drops the table, so
the test reads the schema at this revision, not at head.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from alembic import command

from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import (
    grant_declared_v2_privileges,
    schema_inspector,
)
from tests.fixtures.integration.alembic_v2 import alembic_v2_config

if TYPE_CHECKING:
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before the card images: the inline household jobs revision.
PREVIOUS_REVISION = "b2d498bf5fa3"
PUBLISHED_REPORT_IMAGES_REVISION = "50430a2da57f"
IMAGES_TABLE = "published_report_images"


def test_the_previous_revision_has_no_published_report_images(
    v2_owner_sessions: sessionmaker[Session],
    managed_v2_roles: ManagedV2Roles,
    disposable_v2_database_url: str,
) -> None:
    try:
        command.downgrade(alembic_v2_config(), PREVIOUS_REVISION)
        with v2_owner_sessions() as session:
            downgraded_tables = set(schema_inspector(session).get_table_names())
        command.upgrade(alembic_v2_config(), PUBLISHED_REPORT_IMAGES_REVISION)
        with v2_owner_sessions() as session:
            inspector = schema_inspector(session)
            upgraded_tables = set(inspector.get_table_names())
            foreign_keys = {
                key["name"]: (key["referred_table"], key["options"].get("ondelete"))
                for key in inspector.get_foreign_keys(IMAGES_TABLE)
            }
            checks = {
                check["name"] for check in inspector.get_check_constraints(IMAGES_TABLE)
            }
    finally:
        # The upgrade creates the table afresh, without the roles' grants.
        command.upgrade(alembic_v2_config(), "head")
        grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(managed_v2_roles.deployment_environment),
        )

    assert IMAGES_TABLE not in downgraded_tables
    assert {"published_reports", "published_report_versions"} <= downgraded_tables
    assert IMAGES_TABLE in upgraded_tables
    assert foreign_keys == {
        "fk_published_report_images_user_report_id_published_reports": (
            "published_reports",
            "CASCADE",
        )
    }
    assert checks == {
        "ck_published_report_images_media_type",
        "ck_published_report_images_sha256",
        "ck_published_report_images_size",
    }

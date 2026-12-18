"""Check the revision that adds published reports against disposable Postgres.

Revision 8c867f67f87f, on 1c651058fac5, adds ``published_reports`` and
``published_report_versions``, and the unique constraint on
``user_report_associations (id, report_id)`` a published report's composite
foreign key references; the generated order is corrected so the constraint
exists first. Its downgrade drops both tables, then the constraint. A later
revision drops ``published_report_versions``, so the test reads the schema at
this revision, not at head.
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

# The revision before the published-report tables: dropping dynamic_id.
PREVIOUS_REVISION = "1c651058fac5"
PUBLISHED_REPORTS_REVISION = "8c867f67f87f"
PUBLISHED_TABLES = ("published_reports", "published_report_versions")


def test_the_previous_revision_has_no_published_report_tables(
    v2_owner_sessions: sessionmaker[Session],
    managed_v2_roles: ManagedV2Roles,
    disposable_v2_database_url: str,
) -> None:
    command.upgrade(alembic_v2_config(), "head")
    try:
        command.downgrade(alembic_v2_config(), PREVIOUS_REVISION)
        with v2_owner_sessions() as session:
            inspector = schema_inspector(session)
            downgraded_tables = set(inspector.get_table_names())
            downgraded_unique = {
                constraint["name"]
                for constraint in inspector.get_unique_constraints(
                    "user_report_associations"
                )
            }
        command.upgrade(alembic_v2_config(), PUBLISHED_REPORTS_REVISION)
        with v2_owner_sessions() as session:
            inspector = schema_inspector(session)
            upgraded_tables = set(inspector.get_table_names())
            upgraded_unique = {
                constraint["name"]
                for constraint in inspector.get_unique_constraints(
                    "user_report_associations"
                )
            }
            foreign_keys = {
                key["name"]: (
                    key["options"].get("ondelete"),
                    key["options"].get("onupdate"),
                )
                for key in inspector.get_foreign_keys("published_reports")
            }
    finally:
        # The upgrade creates the tables afresh, without the roles' grants.
        command.upgrade(alembic_v2_config(), "head")
        regranted = grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(managed_v2_roles.deployment_environment),
        )
    assert regranted.can_apply, (regranted.missing_roles, regranted.missing_tables)

    assert downgraded_tables.isdisjoint(PUBLISHED_TABLES)
    assert "uq_user_report_associations_id_report_id" not in downgraded_unique
    assert set(PUBLISHED_TABLES) <= upgraded_tables
    assert "uq_user_report_associations_id_report_id" in upgraded_unique
    assert foreign_keys == {
        "fk_published_reports_user_report_report": ("CASCADE", "RESTRICT")
    }

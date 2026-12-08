"""Check the revision that lets a user-report association have no user, on Postgres.

Revision 52651be86d9d, on 6ec3d17299b6, makes
``user_report_associations.user_id`` nullable, for team reports: user-report
associations with no user. Nothing else changes. The downgrade makes the
column required again, which PostgreSQL refuses while a team report exists.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import grant_declared_v2_privileges
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, schema_shape
from tests.integration.simulation_rows import add_row

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: household runs' tables and household report links.
PREVIOUS_REVISION = "6ec3d17299b6"
TEAM_REPORTS_REVISION = "52651be86d9d"
USER_REPORT_ASSOCIATIONS = "user_report_associations"
# A user-report association needs a report reference; an API v1 report output
# needs no stored report.
API_V1_REPORT_ID = 615


@pytest.fixture
def sessions(
    v2_owner_sessions: sessionmaker[Session],
    managed_v2_roles: ManagedV2Roles,
    disposable_v2_database_url: str,
) -> Iterator[sessionmaker[Session]]:
    """Yield the database owner's Session factories; leave the schema at head."""
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(alembic_v2_config(), "head")
        grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(managed_v2_roles.deployment_environment),
        )


def test_the_revision_makes_the_user_optional_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert scripts.get_revision(TEAM_REPORTS_REVISION).down_revision == (
        PREVIOUS_REVISION
    )
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = schema_shape(sessions)
    command.upgrade(config, TEAM_REPORTS_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)

    parent_associations = parent[USER_REPORT_ASSOCIATIONS]
    assert parent_associations["columns"]["user_id"] == ("UUID", False, None)
    assert revision == {
        **parent,
        USER_REPORT_ASSOCIATIONS: {
            **parent_associations,
            "columns": {
                **parent_associations["columns"],
                "user_id": ("UUID", True, None),
            },
        },
    }
    assert downgraded == parent


def test_the_downgrade_is_refused_while_a_team_report_exists(
    sessions: sessionmaker[Session],
) -> None:
    config = alembic_v2_config()
    command.upgrade(config, "head")
    with sessions.begin() as session:
        add_row(
            session,
            UserReportAssociation,
            user_id=None,
            country_id="us",
            legacy_report_id=API_V1_REPORT_ID,
        )
    try:
        with pytest.raises(IntegrityError, match="contains null values"):
            command.downgrade(config, PREVIOUS_REVISION)
    finally:
        with sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.user_id).is_(None)
                )
            )

    command.downgrade(config, PREVIOUS_REVISION)

"""Check the revision that records whether a report's link shows its households.

Revision c53a2057f664, on d36d7eb200fc (F7 · 1), adds
``user_report_associations.show_households``, not null with a server default
of false: whether the read of a user-report association by its link lists the
households linked to it. The revision writes no row, so every association
stored before it hides its households, as does one stored after it by a
release of API v1 that doesn't map the column. The downgrade drops the column.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select

from policyengine_api.data.v2.models import User
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import grant_declared_v2_privileges
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, schema_shape
from tests.integration.simulation_rows import add_row, stored_table_class

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

# The revision before it: the parameter tree folders' logical parameter counts.
PREVIOUS_REVISION = "d36d7eb200fc"
SHOW_HOUSEHOLDS_REVISION = "c53a2057f664"
USER_REPORT_ASSOCIATIONS = "user_report_associations"
SERVER_CLIENT_ID = "AllowedServerClient0000000000001"
# An API v1 report output needs no stored report.
API_V1_REPORT_ID = 615


def _require_the_revision() -> None:
    """Fail before touching the database when the revision isn't in the chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert SHOW_HOUSEHOLDS_REVISION in {
        script.revision for script in scripts.walk_revisions()
    }
    assert scripts.get_revision(SHOW_HOUSEHOLDS_REVISION).down_revision == (
        PREVIOUS_REVISION
    )


@pytest.fixture
def sessions_before_the_revision(
    v2_owner_sessions: sessionmaker[Session],
    disposable_v2_database_url: str,
) -> Iterator[sessionmaker[Session]]:
    """Yield the owner's Session factories at the parent; leave the schema at head."""
    _require_the_revision()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(config, "head")
        # Put back every declared grant after the downgrade.
        grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(),
        )


def _store_association(
    session: Session, *, user_id: UUID | None, created_by_client_id: str | None = None
) -> UUID:
    """Store an association of an API v1 report without the revision's column."""
    association_id = uuid4()
    add_row(
        session,
        stored_table_class(session, USER_REPORT_ASSOCIATIONS),
        id=association_id,
        user_id=user_id,
        created_by_client_id=created_by_client_id,
        country_id="us",
        legacy_report_id=API_V1_REPORT_ID,
    )
    return association_id


def test_the_revision_adds_only_the_column_and_downgrades_exactly(
    sessions_before_the_revision: sessionmaker[Session],
) -> None:
    sessions = sessions_before_the_revision
    config = alembic_v2_config()
    parent = schema_shape(sessions)
    command.upgrade(config, SHOW_HOUSEHOLDS_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)

    before = parent[USER_REPORT_ASSOCIATIONS]
    assert "show_households" not in before["columns"]
    assert revision == {
        **parent,
        USER_REPORT_ASSOCIATIONS: {
            **before,
            "columns": {
                **before["columns"],
                "show_households": ("BOOLEAN", False, "false"),
            },
        },
    }
    assert downgraded == parent


def test_reports_stored_before_the_revision_hide_their_households(
    sessions_before_the_revision: sessionmaker[Session],
) -> None:
    """A person's report and a team report do, and one an older release stores."""
    sessions = sessions_before_the_revision
    user_id = uuid4()
    association_ids: list[UUID] = []
    try:
        with sessions.begin() as session:
            add_row(session, User, id=user_id, user_type="unauthenticated")
            association_ids += [
                _store_association(session, user_id=user_id),
                _store_association(
                    session, user_id=None, created_by_client_id=SERVER_CLIENT_ID
                ),
            ]

        command.upgrade(alembic_v2_config(), SHOW_HOUSEHOLDS_REVISION)

        with sessions.begin() as session:
            association_ids.append(_store_association(session, user_id=user_id))
        with sessions() as session:
            associations = stored_table_class(session, USER_REPORT_ASSOCIATIONS)
            stored = dict(
                session.execute(
                    select(associations.id, associations.show_households).where(
                        associations.id.in_(association_ids)
                    )
                ).all()
            )
        assert stored == dict.fromkeys(association_ids, False)
    finally:
        with sessions.begin() as session:
            associations = stored_table_class(session, USER_REPORT_ASSOCIATIONS)
            session.execute(
                delete(associations).where(associations.id.in_(association_ids))
            )
            session.execute(delete(User).where(User.id == user_id))

"""Check the revision that records who chooses a user-report association's runs.

Revision 915fb5a82eb3, on 272001a4bb0f, adds two columns to
``user_report_associations`` (D8 · 6). ``owner_chooses_run`` is required and
false unless set: true means the association's runs change only when its
owner chooses, as for an author's or admin's association, a team report, or a
reader's copy of one of those. ``copied_from_user_report_id`` names the
user-report association a copy was made from; its key to the same table sets
it to null when that association is deleted, and it is indexed. The
revision's one data step, the user's explicit migration decision (D8 · 6),
sets ``owner_chooses_run`` for the rows that exist when it runs: team reports,
and the associations of users whose type is then author or admin. The
downgrade removes both columns, their key and their index.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.data.v2.models import User, UserReportAssociation
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import grant_declared_v2_privileges
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, schema_shape
from tests.integration.simulation_rows import add_row

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: user-household associations linked to user-report
# associations.
PREVIOUS_REVISION = "272001a4bb0f"
RUN_CHOICE_REVISION = "915fb5a82eb3"
USER_REPORT_ASSOCIATIONS = "user_report_associations"
SOURCE_KEY = "fk_user_report_associations_copied_from"
SOURCE_INDEX = "ix_user_report_associations_copied_from_user_report_id"
SERVER_CLIENT_ID = "AllowedServerClient0000000000001"
# An API v1 report output needs no stored report.
API_V1_REPORT_ID = 615
# The columns a row has before the revision, enough to store one; the mapped
# class names the revision's columns too, so it can't insert one then.
ROWS_BEFORE_THE_REVISION = sa.table(
    USER_REPORT_ASSOCIATIONS,
    sa.column("id", sa.Uuid()),
    sa.column("user_id", sa.Uuid()),
    sa.column("created_by_client_id", sa.Text()),
    sa.column("country_id", sa.String()),
    sa.column("legacy_report_id", sa.BigInteger()),
)


def _revision_ids() -> set[str]:
    """Return the ID of every revision in API v2's Alembic chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    return {script.revision for script in scripts.walk_revisions()}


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


def _store_row_before_the_revision(
    session: Session, *, user_id: UUID | None, created_by_client_id: str | None = None
) -> UUID:
    """Store a user-report association naming an API v1 report; return its ID."""
    association_id = uuid4()
    session.execute(
        sa.insert(ROWS_BEFORE_THE_REVISION).values(
            id=association_id,
            user_id=user_id,
            created_by_client_id=created_by_client_id,
            country_id="us",
            legacy_report_id=API_V1_REPORT_ID,
        )
    )
    return association_id


def test_the_revision_adds_the_two_columns_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    assert RUN_CHOICE_REVISION in _revision_ids()
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert scripts.get_revision(RUN_CHOICE_REVISION).down_revision == (
        PREVIOUS_REVISION
    )
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = schema_shape(sessions)
    command.upgrade(config, RUN_CHOICE_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)

    before, after = parent[USER_REPORT_ASSOCIATIONS], revision[USER_REPORT_ASSOCIATIONS]
    assert {
        name: shape
        for name, shape in revision.items()
        if name != USER_REPORT_ASSOCIATIONS
    } == {
        name: shape
        for name, shape in parent.items()
        if name != USER_REPORT_ASSOCIATIONS
    }
    assert after["columns"] == {
        **before["columns"],
        "owner_chooses_run": ("BOOLEAN", False, "false"),
        "copied_from_user_report_id": ("UUID", True, None),
    }
    assert after["foreign_keys"] == {
        **before["foreign_keys"],
        SOURCE_KEY: (
            ("copied_from_user_report_id",),
            USER_REPORT_ASSOCIATIONS,
            ("id",),
            "SET NULL",
            None,
        ),
    }
    assert after["indexes"] == {
        **before["indexes"],
        SOURCE_INDEX: (("copied_from_user_report_id",), False, None),
    }
    for part in ("unique_constraints", "checks"):
        assert after[part] == before[part], part
    assert downgraded == parent


def test_the_revision_flags_team_reports_and_authors_and_admins_associations(
    sessions: sessionmaker[Session],
) -> None:
    """The data step sets the flag from each row's user type when it runs.

    A team report, and an author's or admin's association, are flagged; a
    standard user's and a signed-out browser's are not, and no row names a
    copy's source.
    """
    assert RUN_CHOICE_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    user_ids = {user_type: uuid4() for user_type in ("unauthenticated", "standard")}
    user_ids |= {user_type: uuid4() for user_type in ("author", "admin")}
    association_ids: dict[str, UUID] = {}
    try:
        with sessions.begin() as session:
            for user_type, user_id in user_ids.items():
                add_row(
                    session,
                    User,
                    id=user_id,
                    user_type=user_type,
                    primary_country=None if user_type == "unauthenticated" else "us",
                )
                association_ids[user_type] = _store_row_before_the_revision(
                    session, user_id=user_id
                )
            association_ids["team"] = _store_row_before_the_revision(
                session, user_id=None, created_by_client_id=SERVER_CLIENT_ID
            )

        command.upgrade(config, RUN_CHOICE_REVISION)

        with sessions() as session:
            rows = session.execute(
                select(
                    col(UserReportAssociation.id),
                    col(UserReportAssociation.owner_chooses_run),
                    col(UserReportAssociation.copied_from_user_report_id),
                ).where(
                    col(UserReportAssociation.id).in_(list(association_ids.values()))
                )
            ).all()
        stored = {row[0]: (row[1], row[2]) for row in rows}
        assert {name: stored[row_id] for name, row_id in association_ids.items()} == {
            "unauthenticated": (False, None),
            "standard": (False, None),
            "author": (True, None),
            "admin": (True, None),
            "team": (True, None),
        }
    finally:
        command.upgrade(config, "head")
        with sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id).in_(list(association_ids.values()))
                )
            )
            session.execute(delete(User).where(col(User.id).in_(user_ids.values())))


def test_deleting_the_source_clears_a_copys_source_and_keeps_its_flag(
    sessions: sessionmaker[Session],
) -> None:
    """The key to a copy's source sets it to null; the copy and its flag stay."""
    assert RUN_CHOICE_REVISION in _revision_ids()
    command.upgrade(alembic_v2_config(), "head")
    source_id, copy_id = uuid4(), uuid4()
    reader_id = uuid4()
    with sessions.begin() as session:
        add_row(session, User, id=reader_id, user_type="unauthenticated")
        add_row(
            session,
            UserReportAssociation,
            id=source_id,
            user_id=None,
            created_by_client_id=SERVER_CLIENT_ID,
            country_id="us",
            legacy_report_id=API_V1_REPORT_ID,
            owner_chooses_run=True,
        )
        add_row(
            session,
            UserReportAssociation,
            id=copy_id,
            user_id=reader_id,
            country_id="us",
            legacy_report_id=API_V1_REPORT_ID,
            owner_chooses_run=True,
            copied_from_user_report_id=source_id,
        )
    try:
        with sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id) == source_id
                )
            )
        with sessions() as session:
            copy = session.get(UserReportAssociation, copy_id)
            assert copy is not None
            assert copy.copied_from_user_report_id is None
            assert copy.owner_chooses_run is True
    finally:
        with sessions.begin() as session:
            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id).in_([source_id, copy_id])
                )
            )
            session.execute(delete(User).where(col(User.id) == reader_id))

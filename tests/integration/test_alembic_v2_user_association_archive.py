"""Check the revision that records whether a person archived a user association.

Revision 0aa7606b7d00, on d36d7eb200fc, adds ``archived`` to each of
``user_report_associations``, ``user_policies``, ``user_household_associations``
and ``user_dynamics`` (F3 · 1): required, false unless set, through a server
default that PostgreSQL stores without rewriting a table. It has no data step,
so every row stored before it reads false. The downgrade drops the four
columns, and nothing else changes either way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Dynamic,
    User,
    UserDynamic,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
)
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import grant_declared_v2_privileges
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, schema_shape
from tests.integration.simulation_rows import add_row, stored_table_class
from tests.integration.stored_report_rows import delete_catalog, store_catalog

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.stored_report_rows import CatalogRows

# The revision before it: parameter tree folders' logical parameter counts.
PREVIOUS_REVISION = "d36d7eb200fc"
ARCHIVE_REVISION = "0aa7606b7d00"
ARCHIVED_TABLES = (
    "user_report_associations",
    "user_policies",
    "user_household_associations",
    "user_dynamics",
)
# API v1 records that need no stored row: a report output, a policy and a
# household.
API_V1_REPORT_ID = 615
API_V1_POLICY_ID = 95762
API_V1_HOUSEHOLD_ID = 27


def _revision_ids() -> set[str]:
    """Return the ID of every revision in API v2's Alembic chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    return {script.revision for script in scripts.walk_revisions()}


@pytest.fixture
def sessions(
    v2_owner_sessions: sessionmaker[Session],
    disposable_v2_database_url: str,
) -> Iterator[sessionmaker[Session]]:
    """Yield the database owner's Session factories; leave the schema at head."""
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(alembic_v2_config(), "head")
        grant_declared_v2_privileges(
            disposable_v2_database_url,
            declared_privileges(),
        )


@dataclass(frozen=True)
class StoredAssociations:
    """One association of each kind, by table, and the user and dynamic they name."""

    user_id: UUID
    dynamic_id: UUID
    association_ids: dict[str, UUID]


def _store_associations_before_the_revision(
    session: Session, catalog: CatalogRows
) -> StoredAssociations:
    """Store one row in each of the four tables, as the database holds them before.

    Each is stored through its table as reflected: the head's models name
    ``archived`` too. The user and the dynamic are tables the revision leaves.
    """
    user_id, dynamic_id = uuid4(), uuid4()
    add_row(session, User, id=user_id, user_type="unauthenticated")
    add_row(
        session,
        Dynamic,
        id=dynamic_id,
        country_id=catalog.country,
        tax_benefit_model_id=catalog.model_id,
        tax_benefit_model_version_id=catalog.version_id,
        canonicalization_version=1,
        content_hash=uuid4().hex * 2,
    )
    references = {
        "user_report_associations": {"legacy_report_id": API_V1_REPORT_ID},
        "user_policies": {"legacy_policy_id": API_V1_POLICY_ID},
        "user_household_associations": {"legacy_household_id": API_V1_HOUSEHOLD_ID},
        "user_dynamics": {"dynamic_id": dynamic_id},
    }
    association_ids = {table: uuid4() for table in ARCHIVED_TABLES}
    for table, reference in references.items():
        add_row(
            session,
            stored_table_class(session, table),
            id=association_ids[table],
            user_id=user_id,
            country_id=catalog.country,
            **reference,
        )
    return StoredAssociations(
        user_id=user_id, dynamic_id=dynamic_id, association_ids=association_ids
    )


def test_rows_stored_before_the_revision_are_not_archived(
    sessions: sessionmaker[Session],
) -> None:
    """Every row stored at the parent revision reads ``archived`` false after it."""
    assert ARCHIVE_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    with sessions.begin() as session:
        catalog = store_catalog(session, "us")
        stored = _store_associations_before_the_revision(session, catalog)
    try:
        command.upgrade(config, ARCHIVE_REVISION)

        models = {
            "user_report_associations": UserReportAssociation,
            "user_policies": UserPolicy,
            "user_household_associations": UserHouseholdAssociation,
            "user_dynamics": UserDynamic,
        }
        with sessions() as session:
            archived = {
                table: session.scalar(
                    select(col(model.archived)).where(
                        col(model.id) == stored.association_ids[table]
                    )
                )
                for table, model in models.items()
            }
        assert archived == dict.fromkeys(ARCHIVED_TABLES, False)
    finally:
        command.upgrade(config, "head")
        with sessions.begin() as session:
            # Deleting the user deletes its four associations.
            session.execute(delete(User).where(col(User.id) == stored.user_id))
            session.execute(delete(Dynamic).where(col(Dynamic.id) == stored.dynamic_id))
            delete_catalog(session, catalog)


def test_the_revision_downgrades_and_upgrades_again(
    sessions: sessionmaker[Session],
) -> None:
    """The revision adds only the four columns; its downgrade restores the parent.

    Each column is ``BOOLEAN NOT NULL`` with the server default ``false``.
    Upgrading again after the downgrade gives the same schema.
    """
    assert ARCHIVE_REVISION in _revision_ids()
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    assert scripts.get_revision(ARCHIVE_REVISION).down_revision == PREVIOUS_REVISION
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = schema_shape(sessions)
    command.upgrade(config, ARCHIVE_REVISION)
    revision = schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = schema_shape(sessions)
    command.upgrade(config, ARCHIVE_REVISION)
    upgraded_again = schema_shape(sessions)

    assert {
        name: shape for name, shape in revision.items() if name not in ARCHIVED_TABLES
    } == {name: shape for name, shape in parent.items() if name not in ARCHIVED_TABLES}
    for table in ARCHIVED_TABLES:
        before, after = parent[table], revision[table]
        assert after["columns"] == {
            **before["columns"],
            "archived": ("BOOLEAN", False, "false"),
        }, table
        for part in ("foreign_keys", "unique_constraints", "indexes", "checks"):
            assert after[part] == before[part], (table, part)
    assert downgraded == parent
    assert upgraded_again == revision

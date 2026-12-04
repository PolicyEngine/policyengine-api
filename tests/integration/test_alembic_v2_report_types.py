"""Check the revision that makes every report name its type, on disposable Postgres.

Revision 24b571d7d079, on 7dcd2cd14330, makes ``reports.type`` required and
adds ``ck_reports_type``: the type is ``economy``, ``household`` or
``budget_window``, a report names a household exactly when it is a household
report, and it has a budget window exactly when it is a budget window. Before
it, the simulation service stored a budget window as ``economy`` and some
reports had no type, so the revision first sets each report's type from its
``household_id`` and ``budget_window_size``: its one data step, the user's
explicit migration decision (D1 · 8). The downgrade removes the check and
makes the column optional again; the types it set stay.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import select, update
from sqlalchemy.dialects import postgresql
from sqlmodel import col

from policyengine_api.data.v2.models import Household, Report
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import (
    grant_declared_v2_privileges,
    schema_inspector,
)
from tests.fixtures.integration.alembic_v2 import alembic_v2_config
from tests.integration.simulation_rows import add_row, refused
from tests.integration.stored_report_rows import (
    CatalogRows,
    delete_catalog,
    store_catalog,
    store_report,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: saved reports' current runs.
PREVIOUS_REVISION = "7dcd2cd14330"
REPORT_TYPES_REVISION = "24b571d7d079"


def _revision_ids() -> set[str]:
    """Return the ID of every revision in the v2 migration chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    return {script.revision for script in scripts.walk_revisions()}


def _reports_shape(sessions: sessionmaker[Session]) -> dict[str, Any]:
    """Reflect the ``reports`` table's columns and checks."""
    with sessions() as session:
        inspector = schema_inspector(session)
        return {
            "columns": {
                column["name"]: (
                    column["type"].compile(dialect=postgresql.dialect()),
                    column["nullable"],
                )
                for column in inspector.get_columns("reports")
            },
            "checks": {
                check["name"]: check["sqltext"]
                for check in inspector.get_check_constraints("reports")
            },
        }


def _store_household(session: Session, catalog: CatalogRows) -> UUID:
    """Store a household in the catalog's country; ``delete_catalog`` removes it."""
    household_id = uuid4()
    add_row(
        session,
        Household,
        id=household_id,
        country_id=catalog.country,
        household_data={},
        canonicalization_version=1,
        content_hash=uuid4().hex * 2,
    )
    catalog.household_ids.append(household_id)
    return household_id


def _set_type(session: Session, report_id: UUID, report_type: str | None) -> None:
    session.execute(
        update(Report).where(col(Report.id) == report_id).values(type=report_type)
    )


def _stored_types(session: Session, report_ids: dict[str, UUID]) -> dict[str, str]:
    rows = session.execute(
        select(col(Report.id), col(Report.type)).where(
            col(Report.id).in_(list(report_ids.values()))
        )
    ).all()
    type_by_id: dict[UUID, str] = {row[0]: row[1] for row in rows}
    return {name: type_by_id[report_id] for name, report_id in report_ids.items()}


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


def test_the_revision_sets_each_reports_type_then_requires_it(
    sessions: sessionmaker[Session],
) -> None:
    """Each report takes the type its columns give; the downgrade keeps them.

    Before the revision, reports are stored as the simulation service stored
    them: a budget window as ``economy``, and some reports with no type.
    """
    assert REPORT_TYPES_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = _reports_shape(sessions)
    with sessions.begin() as session:
        catalog = store_catalog(session, "us")
        reports = {
            "economy": store_report(session, catalog),
            "economy_without_type": store_report(session, catalog),
            "household": store_report(
                session, catalog, household_id=_store_household(session, catalog)
            ),
            "household_without_type": store_report(
                session, catalog, household_id=_store_household(session, catalog)
            ),
            "window_as_economy": store_report(session, catalog, budget_window_size=3),
            "one_year_window_without_type": store_report(
                session, catalog, budget_window_size=1
            ),
        }
        report_ids = {name: report.report_id for name, report in reports.items()}
        for name, stored_type in (
            ("economy", "economy"),
            ("economy_without_type", None),
            ("household", "household"),
            ("household_without_type", None),
            ("window_as_economy", "economy"),
            ("one_year_window_without_type", None),
        ):
            _set_type(session, report_ids[name], stored_type)

    try:
        command.upgrade(config, REPORT_TYPES_REVISION)
        revision = _reports_shape(sessions)
        with sessions() as session:
            set_types = _stored_types(session, report_ids)
        command.downgrade(config, PREVIOUS_REVISION)
        downgraded = _reports_shape(sessions)
        with sessions() as session:
            kept_types = _stored_types(session, report_ids)
    finally:
        with sessions.begin() as session:
            delete_catalog(session, catalog)

    assert set_types == {
        "economy": "economy",
        "economy_without_type": "economy",
        "household": "household",
        "household_without_type": "household",
        "window_as_economy": "budget_window",
        "one_year_window_without_type": "budget_window",
    }
    assert kept_types == set_types
    assert parent["columns"]["type"] == ("VARCHAR(128)", True)
    assert revision["columns"] == {
        **parent["columns"],
        "type": ("VARCHAR(128)", False),
    }
    assert set(revision["checks"]) - set(parent["checks"]) == {"ck_reports_type"}
    assert {
        name: sqltext
        for name, sqltext in revision["checks"].items()
        if name != "ck_reports_type"
    } == parent["checks"]
    assert downgraded == parent


def test_the_database_refuses_a_type_that_disagrees_with_the_report(
    sessions: sessionmaker[Session],
) -> None:
    """A report's type must be one of the three, and match its columns."""
    command.upgrade(alembic_v2_config(), "head")
    with sessions() as session:
        try:
            catalog = store_catalog(session, "us")
            economy = store_report(session, catalog).report_id
            household = store_report(
                session, catalog, household_id=_store_household(session, catalog)
            ).report_id
            window = store_report(session, catalog, budget_window_size=2).report_id

            # Each write, with the constraint that refuses it.
            for constraint, report_id, refused_type in (
                ("ck_reports_type", economy, "budget_window"),
                ("ck_reports_type", economy, "household"),
                ("ck_reports_type", economy, "single_year"),
                ("ck_reports_type", household, "economy"),
                ("ck_reports_type", window, "economy"),
                ('"type" of relation "reports"', window, None),
            ):
                with refused(session, match=constraint):
                    _set_type(session, report_id, refused_type)

            assert _stored_types(
                session,
                {"economy": economy, "household": household, "window": window},
            ) == {
                "economy": "economy",
                "household": "household",
                "window": "budget_window",
            }
        finally:
            session.rollback()

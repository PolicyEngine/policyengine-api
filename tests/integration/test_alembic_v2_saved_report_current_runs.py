"""Check the revision that stores a saved report's current run, on disposable Postgres.

Revision 7dcd2cd14330, on 50430a2da57f, adds two nullable columns to
``user_report_associations``: ``current_report_run_id``, the current report
run of an economy or household report, and ``current_budget_window_run_id``,
the current budget-window run of a budget window. Each is a foreign key
together with the saved report's ``report_id``, to ``report_runs`` and to
``budget_window_runs``, so the run must be one of that report's, and
``RESTRICT`` keeps a current run from being deleted; each is indexed. Checks
allow at most one of them, and either only on a saved report that names a
report. ``report_runs`` gains the unique constraint on ``(id, report_id)``
that the first key refers to; ``budget_window_runs`` already has one. Nothing
else changes, and the downgrade removes exactly those.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, update
from sqlalchemy.dialects import postgresql
from sqlmodel import col

from policyengine_api.data.v2.models import (
    BudgetWindowRun,
    ReportRun,
    User,
    UserReportAssociation,
)
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import (
    grant_declared_v2_privileges,
    schema_inspector,
)
from tests.fixtures.integration.alembic_v2 import alembic_v2_config, table_columns
from tests.integration.simulation_rows import add_row, refused
from tests.integration.stored_report_rows import (
    BudgetWindowYear,
    RunSettings,
    store_budget_window_run,
    store_catalog,
    store_report,
    store_report_run,
    store_year_simulations,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: published reports' card images.
PREVIOUS_REVISION = "50430a2da57f"
CURRENT_RUN_REVISION = "7dcd2cd14330"
SAVED_REPORTS = "user_report_associations"
VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}
OTHER_VERSIONS = {**VERSIONS, "policyengine_version": "4.3.0"}


def _revision_ids() -> set[str]:
    """Return the ID of every revision in the v2 migration chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    return {script.revision for script in scripts.walk_revisions()}


def _schema_shape(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Reflect every table's columns, keys, unique constraints, indexes and checks."""
    with sessions() as session:
        inspector = schema_inspector(session)
        return {
            table_name: {
                "columns": {
                    column["name"]: (
                        column["type"].compile(dialect=postgresql.dialect()),
                        column["nullable"],
                        column.get("default"),
                    )
                    for column in inspector.get_columns(table_name)
                },
                "foreign_keys": {
                    key["name"]: (
                        tuple(key["constrained_columns"]),
                        key["referred_table"],
                        tuple(key["referred_columns"]),
                        key["options"].get("ondelete"),
                    )
                    for key in inspector.get_foreign_keys(table_name)
                },
                "unique_constraints": {
                    unique["name"]: tuple(unique["column_names"])
                    for unique in inspector.get_unique_constraints(table_name)
                },
                "indexes": {
                    index["name"]: (
                        tuple(index["column_names"]),
                        index["unique"],
                        index.get("dialect_options", {}).get("postgresql_where"),
                    )
                    for index in inspector.get_indexes(table_name)
                    # A unique constraint's own index is listed with the constraints.
                    if "duplicates_constraint" not in index
                },
                "checks": {
                    check["name"]: check["sqltext"]
                    for check in inspector.get_check_constraints(table_name)
                },
            }
            for table_name in inspector.get_table_names(schema="public")
            if table_name != "alembic_version"
        }


def _added(parent: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    """Return what the revision added to one part of a table; check it kept the rest."""
    assert {name: revision.get(name) for name in parent} == parent
    return {name: value for name, value in revision.items() if name not in parent}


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


@pytest.fixture
def session(sessions: sessionmaker[Session]) -> Iterator[Session]:
    """Yield an owner's Session at head whose writes are rolled back afterwards."""
    command.upgrade(alembic_v2_config(), "head")
    with sessions() as database_session:
        try:
            yield database_session
        finally:
            database_session.rollback()


def test_the_revision_adds_the_current_run_keys_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    assert CURRENT_RUN_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = _schema_shape(sessions)
    command.upgrade(config, CURRENT_RUN_REVISION)
    revision = _schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = _schema_shape(sessions)

    assert set(revision) == set(parent)
    assert sorted(
        table_name
        for table_name in parent
        if revision[table_name] != parent[table_name]
    ) == ["report_runs", SAVED_REPORTS]
    saved_before, saved_after = parent[SAVED_REPORTS], revision[SAVED_REPORTS]
    assert _added(saved_before["columns"], saved_after["columns"]) == {
        "current_report_run_id": ("UUID", True, None),
        "current_budget_window_run_id": ("UUID", True, None),
    }
    assert _added(saved_before["foreign_keys"], saved_after["foreign_keys"]) == {
        "fk_user_report_associations_current_report_run": (
            ("current_report_run_id", "report_id"),
            "report_runs",
            ("id", "report_id"),
            "RESTRICT",
        ),
        "fk_user_report_associations_current_budget_window_run": (
            ("current_budget_window_run_id", "report_id"),
            "budget_window_runs",
            ("id", "report_id"),
            "RESTRICT",
        ),
    }
    assert _added(saved_before["indexes"], saved_after["indexes"]) == {
        "ix_user_report_associations_current_report_run_id": (
            ("current_report_run_id",),
            False,
            None,
        ),
        "ix_user_report_associations_current_budget_window_run_id": (
            ("current_budget_window_run_id",),
            False,
            None,
        ),
    }
    assert set(_added(saved_before["checks"], saved_after["checks"])) == {
        "ck_user_report_associations_one_current_run",
        "ck_user_report_associations_current_run_report",
    }
    assert saved_after["unique_constraints"] == saved_before["unique_constraints"]
    runs_before, runs_after = parent["report_runs"], revision["report_runs"]
    assert _added(
        runs_before["unique_constraints"], runs_after["unique_constraints"]
    ) == {"uq_report_runs_id_report": ("id", "report_id")}
    for part in ("columns", "foreign_keys", "indexes", "checks"):
        assert runs_after[part] == runs_before[part], part
    assert downgraded == parent


def _saved_report_rows(session: Session) -> dict[str, UUID]:
    """Store a report with a run, a budget window with a year, and a saved report.

    The saved report names the economy report and no run yet; the other
    report has a run of its own.
    """
    catalog = store_catalog(session, "us")
    economy = store_report(session, catalog)
    other = store_report(session, catalog)
    window = store_report(session, catalog, budget_window_size=2)
    window_run_id = store_budget_window_run(
        session, catalog, window, RunSettings(versions=VERSIONS)
    )
    year_run_id = store_report_run(
        session,
        catalog,
        store_year_simulations(session, catalog, window, 2026),
        RunSettings(
            versions=VERSIONS,
            budget_window_year=BudgetWindowYear(
                budget_window_run_id=window_run_id, year=2026
            ),
        ),
    ).report_run_id
    user_id = uuid4()
    add_row(session, User, id=user_id, user_type="unauthenticated")
    saved_report_id = uuid4()
    add_row(
        session,
        UserReportAssociation,
        id=saved_report_id,
        user_id=user_id,
        country_id="us",
        report_id=economy.report_id,
    )
    return {
        "saved_report": saved_report_id,
        "economy": economy.report_id,
        "economy_run": store_report_run(
            session, catalog, economy, RunSettings(versions=VERSIONS)
        ).report_run_id,
        "other_run": store_report_run(
            session, catalog, other, RunSettings(versions=OTHER_VERSIONS)
        ).report_run_id,
        "window": window.report_id,
        "window_run": window_run_id,
        "window_year_run": year_run_id,
        "user": user_id,
    }


def _set_saved_report(session: Session, saved_report_id: UUID, **values: Any) -> None:
    session.execute(
        update(UserReportAssociation)
        .where(col(UserReportAssociation.id) == saved_report_id)
        .values(**values)
    )


def test_the_database_refuses_a_current_run_the_saved_report_cannot_have(
    session: Session,
) -> None:
    assert {"current_report_run_id", "current_budget_window_run_id"} <= set(
        table_columns(session, SAVED_REPORTS)
    )
    rows = _saved_report_rows(session)
    saved_report_id = rows["saved_report"]

    # Each write, with the constraint that refuses it.
    for constraint, refused_values in (
        # A run of another report.
        (
            "fk_user_report_associations_current_report_run",
            {"current_report_run_id": rows["other_run"]},
        ),
        # A budget-window run of another report.
        (
            "fk_user_report_associations_current_budget_window_run",
            {"current_budget_window_run_id": rows["window_run"]},
        ),
        # Two current runs, each one of the window's own: its budget-window run
        # and its year's report run.
        (
            "ck_user_report_associations_one_current_run",
            {
                "report_id": rows["window"],
                "budget_window_years": 2,
                "current_report_run_id": rows["window_year_run"],
                "current_budget_window_run_id": rows["window_run"],
            },
        ),
        # A run on a saved report that names only a v1 report output.
        (
            "ck_user_report_associations_current_run_report",
            {
                "report_id": None,
                "legacy_report_id": 615,
                "current_report_run_id": rows["economy_run"],
            },
        ),
    ):
        with refused(session, match=constraint):
            _set_saved_report(session, saved_report_id, **refused_values)

    _set_saved_report(
        session, saved_report_id, current_report_run_id=rows["economy_run"]
    )
    with refused(session, match="fk_user_report_associations_current_report_run"):
        session.execute(
            delete(ReportRun).where(col(ReportRun.id) == rows["economy_run"])
        )
    _set_saved_report(
        session,
        saved_report_id,
        report_id=rows["window"],
        budget_window_years=2,
        current_report_run_id=None,
        current_budget_window_run_id=rows["window_run"],
    )
    with refused(
        session, match="fk_user_report_associations_current_budget_window_run"
    ):
        session.execute(
            delete(BudgetWindowRun).where(col(BudgetWindowRun.id) == rows["window_run"])
        )
    stored = session.get(UserReportAssociation, saved_report_id)
    assert stored is not None
    session.refresh(stored)
    assert (stored.report_id, stored.current_budget_window_run_id) == (
        rows["window"],
        rows["window_run"],
    )

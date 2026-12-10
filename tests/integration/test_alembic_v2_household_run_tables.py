"""Check the revision that adds household runs' tables and household report links.

Revision 6ec3d17299b6, on 24b571d7d079, adds three tables, on disposable
Postgres here:

- ``household_run_variables``: the variables a household simulation run
  calculated, one row per run. A household run with no row calculated every
  variable.
- ``household_run_calculations``: a household simulation run's stored extra
  calculations and their results. Identical requests join one calculation
  that hasn't failed; a failed one never counts.
- ``user_report_household_reports``: links an economy report's saved row to a
  household report's saved row of the same owner in the same country.

Both household tables name their run together with its simulation, and that
simulation together with its type, which must be ``household``, so the
database accepts them only for household runs; deleting the run or the
simulation deletes them. Deleting either saved row deletes its links, and
moving the saved rows to another owner, as signing in to an existing account
does, moves their links with them. The unique constraints ``simulations (id,
simulation_type)``, ``simulation_runs (id, simulation_id)`` and
``user_report_associations (id, user_id, country_id)`` are what those keys
refer to. Nothing else changes, and the downgrade removes exactly those.

The next revision, 272001a4bb0f, drops ``user_report_household_reports``, and
API v1 no longer maps it, so these tests run at 6ec3d17299b6 itself and map
that table from the database.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.automap import automap_base
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Simulation,
    SimulationRun,
    User,
    UserReportAssociation,
)
from policyengine_api.data.v2.privileges import declared_privileges
from policyengine_api.services.v2.identity.database_connectors.updates import (
    reassign_user_associations,
)
from tests.fixtures.database_sessions import (
    grant_declared_v2_privileges,
    schema_inspector,
)
from tests.fixtures.integration.alembic_v2 import alembic_v2_config
from tests.integration.simulation_rows import (
    RUN_VERSIONS,
    PublicApiRows,
    add_row,
    insert_public_api_rows,
    refused,
    stored_table_class,
    v2_model,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: saved reports' current runs.
PREVIOUS_REVISION = "24b571d7d079"
HOUSEHOLD_RUN_TABLES_REVISION = "6ec3d17299b6"
RUN_VARIABLES = "household_run_variables"
RUN_CALCULATIONS = "household_run_calculations"
HOUSEHOLD_REPORT_LINKS = "user_report_household_reports"
NEW_TABLES = frozenset({RUN_VARIABLES, RUN_CALCULATIONS, HOUSEHOLD_REPORT_LINKS})
UNFAILED_CALCULATIONS = "(status <> 'failed'::v2_simulation_status)"
FINISHED_AT = datetime(2026, 12, 3, 9, tzinfo=UTC)
# A calculation's key: a SHA-256 digest, 64 lowercase hex digits.
CALCULATION_KEY = "ab" * 32
OTHER_CALCULATION_KEY = "cd" * 32
EARNINGS_VARIATION = [
    [{"name": "employment_income", "min": 0, "max": 200_000, "count": 401}]
]


def _revision_ids() -> set[str]:
    """Return the ID of every revision in API v2's Alembic chain."""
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
                "primary_key": tuple(
                    inspector.get_pk_constraint(table_name)["constrained_columns"]
                ),
                "foreign_keys": {
                    key["name"]: (
                        tuple(key["constrained_columns"]),
                        key["referred_table"],
                        tuple(key["referred_columns"]),
                        key["options"].get("ondelete"),
                        key["options"].get("onupdate"),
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
    """Yield an owner's Session at 6ec3d17299b6; its writes are rolled back afterwards.

    The schema is upgraded to head and then downgraded to the revision, from
    whatever revision an earlier test left. The ``sessions`` fixture upgrades
    it to head again afterwards.
    """
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, HOUSEHOLD_RUN_TABLES_REVISION)
    with sessions() as database_session:
        try:
            yield database_session
        finally:
            database_session.rollback()


def _check_new_tables(revision: dict[str, Any]) -> None:
    """Check the three new tables' columns, keys, indexes and checks."""
    run_key = ("simulation_run_id", "simulation_id")
    simulation_key = ("simulation_id", "simulation_type")
    variables = revision[RUN_VARIABLES]
    assert variables["columns"] == {
        "simulation_run_id": ("UUID", False, None),
        "simulation_id": ("UUID", False, None),
        "simulation_type": ("v2_simulation_type", False, None),
        "variables": ("JSON", False, None),
        "created_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
    }
    assert variables["primary_key"] == ("simulation_run_id",)
    assert variables["foreign_keys"] == {
        "fk_household_run_variables_run": (
            run_key,
            "simulation_runs",
            ("id", "simulation_id"),
            "CASCADE",
            None,
        ),
        "fk_household_run_variables_simulation": (
            simulation_key,
            "simulations",
            ("id", "simulation_type"),
            "CASCADE",
            None,
        ),
    }
    assert set(variables["checks"]) == {
        "ck_household_run_variables_household",
        "ck_household_run_variables_variables",
    }
    assert variables["indexes"] == variables["unique_constraints"] == {}

    calculations = revision[RUN_CALCULATIONS]
    assert calculations["columns"] == {
        "id": ("UUID", False, None),
        "created_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "updated_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "simulation_run_id": ("UUID", False, None),
        "simulation_id": ("UUID", False, None),
        "simulation_type": ("v2_simulation_type", False, None),
        "variables": ("JSON", False, None),
        "axes": ("JSON", True, None),
        "key_version": ("INTEGER", False, None),
        "calculation_key": ("VARCHAR(64)", False, None),
        "status": ("v2_simulation_status", False, None),
        "modal_call_id": ("VARCHAR(255)", True, None),
        "error_message": ("VARCHAR", True, None),
        "result": ("JSON", True, None),
        "started_at": ("TIMESTAMP WITH TIME ZONE", True, None),
        "completed_at": ("TIMESTAMP WITH TIME ZONE", True, None),
    }
    assert calculations["primary_key"] == ("id",)
    assert calculations["foreign_keys"] == {
        "fk_household_run_calculations_run": (
            run_key,
            "simulation_runs",
            ("id", "simulation_id"),
            "CASCADE",
            None,
        ),
        "fk_household_run_calculations_simulation": (
            simulation_key,
            "simulations",
            ("id", "simulation_type"),
            "CASCADE",
            None,
        ),
    }
    assert calculations["indexes"] == {
        "ix_household_run_calculations_simulation_run_id": (
            ("simulation_run_id",),
            False,
            None,
        ),
        "ix_household_run_calculations_status_started_at": (
            ("status", "started_at"),
            False,
            None,
        ),
        "uq_household_run_calculations_unfailed": (
            ("simulation_run_id", "key_version", "calculation_key"),
            True,
            UNFAILED_CALCULATIONS,
        ),
    }
    assert calculations["unique_constraints"] == {}
    assert set(calculations["checks"]) == {
        "ck_household_run_calculations_household",
        "ck_household_run_calculations_variables",
        "ck_household_run_calculations_axes",
        "ck_household_run_calculations_key_version",
        "ck_household_run_calculations_calculation_key",
        "ck_household_run_calculations_finished_completion",
        "ck_household_run_calculations_result_when_succeeded",
    }

    links = revision[HOUSEHOLD_REPORT_LINKS]
    assert links["columns"] == {
        "id": ("UUID", False, None),
        "created_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "updated_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "user_report_id": ("UUID", False, None),
        "household_user_report_id": ("UUID", False, None),
        "user_id": ("UUID", False, None),
        "country_id": ("VARCHAR(2)", False, None),
    }
    assert links["primary_key"] == ("id",)
    assert links["foreign_keys"] == {
        "fk_user_report_household_reports_user_report": (
            ("user_report_id", "user_id", "country_id"),
            "user_report_associations",
            ("id", "user_id", "country_id"),
            "CASCADE",
            "CASCADE",
        ),
        "fk_user_report_household_reports_household_user_report": (
            ("household_user_report_id", "user_id", "country_id"),
            "user_report_associations",
            ("id", "user_id", "country_id"),
            "CASCADE",
            "CASCADE",
        ),
    }
    assert links["unique_constraints"] == {
        "uq_user_report_household_reports_link": (
            "user_report_id",
            "household_user_report_id",
        )
    }
    assert links["indexes"] == {
        "ix_user_report_household_reports_household_user_report_id": (
            ("household_user_report_id",),
            False,
            None,
        )
    }
    assert set(links["checks"]) == {"ck_user_report_household_reports_two_rows"}


def test_the_revision_adds_the_household_run_tables_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    assert HOUSEHOLD_RUN_TABLES_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = _schema_shape(sessions)
    command.upgrade(config, HOUSEHOLD_RUN_TABLES_REVISION)
    revision = _schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = _schema_shape(sessions)

    assert set(revision) == set(parent) | NEW_TABLES
    assert sorted(
        table_name
        for table_name in parent
        if revision[table_name] != parent[table_name]
    ) == ["simulation_runs", "simulations", "user_report_associations"]
    for table_name, constraint_name, columns in (
        ("simulations", "uq_simulations_id_type", ("id", "simulation_type")),
        (
            "simulation_runs",
            "uq_simulation_runs_id_simulation",
            ("id", "simulation_id"),
        ),
        (
            "user_report_associations",
            "uq_user_report_associations_id_user_country",
            ("id", "user_id", "country_id"),
        ),
    ):
        before, after = parent[table_name], revision[table_name]
        assert _added(before["unique_constraints"], after["unique_constraints"]) == {
            constraint_name: columns
        }
        for part in ("columns", "primary_key", "foreign_keys", "indexes", "checks"):
            assert after[part] == before[part], (table_name, part)
    _check_new_tables(revision)
    assert downgraded == parent


def _store_simulation_with_run(
    session: Session, public_api_rows: PublicApiRows, simulation_type: str
) -> dict[str, UUID]:
    """Store a household or economy simulation of 2026 and one succeeded run of it."""
    ids = {"simulation": uuid4(), "run": uuid4()}
    inputs = (
        {"household_id": public_api_rows.household_id}
        if simulation_type == "household"
        else {"dataset_id": public_api_rows.dataset_id}
    )
    add_row(
        session,
        Simulation,
        id=ids["simulation"],
        simulation_type=simulation_type,
        tax_benefit_model_version_id=public_api_rows.version_id,
        year=2026,
        **inputs,
    )
    add_row(
        session,
        SimulationRun,
        id=ids["run"],
        simulation_id=ids["simulation"],
        tax_benefit_model_version_id=public_api_rows.version_id,
        year=2026,
        status="succeeded",
        completed_at=FINISHED_AT,
        **RUN_VERSIONS,
    )
    return ids


def _calculation(run: dict[str, UUID], **values: object) -> dict[str, object]:
    """Build a pending earnings variation calculation of ``run``, with ``values``."""
    return {
        "id": uuid4(),
        "simulation_run_id": run["run"],
        "simulation_id": run["simulation"],
        "simulation_type": "household",
        "variables": ["employment_income", "household_net_income"],
        "axes": EARNINGS_VARIATION,
        "key_version": 1,
        "calculation_key": CALCULATION_KEY,
        "status": "pending",
    } | values


def _count(session: Session, model: type[Any], *conditions: Any) -> int:
    """Count the model's rows that meet ``conditions``."""
    return session.execute(
        select(func.count()).select_from(model).where(*conditions)
    ).scalar_one()


def test_the_household_run_tables_accept_only_household_runs(
    session: Session,
) -> None:
    run_variables = v2_model(RUN_VARIABLES)
    run_calculations = v2_model(RUN_CALCULATIONS)
    public_api_rows = insert_public_api_rows(session)
    household = _store_simulation_with_run(session, public_api_rows, "household")
    other_household = _store_simulation_with_run(session, public_api_rows, "household")
    economy = _store_simulation_with_run(session, public_api_rows, "economy")
    household_row = {
        "simulation_run_id": household["run"],
        "simulation_id": household["simulation"],
        "simulation_type": "household",
    }

    # Each write, with the constraint that refuses it.
    for model, constraint, refused_values in (
        # An economy run, named as a household simulation's.
        (
            run_variables,
            "fk_household_run_variables_simulation",
            {
                "simulation_run_id": economy["run"],
                "simulation_id": economy["simulation"],
                "simulation_type": "household",
                "variables": ["household_net_income"],
            },
        ),
        # An economy run, named as what it is.
        (
            run_variables,
            "ck_household_run_variables_household",
            {
                "simulation_run_id": economy["run"],
                "simulation_id": economy["simulation"],
                "simulation_type": "economy",
                "variables": ["household_net_income"],
            },
        ),
        # A household run, named with another simulation.
        (
            run_variables,
            "fk_household_run_variables_run",
            household_row
            | {
                "simulation_id": other_household["simulation"],
                "variables": ["household_net_income"],
            },
        ),
        (
            run_variables,
            "ck_household_run_variables_variables",
            household_row | {"variables": []},
        ),
        (
            run_variables,
            "ck_household_run_variables_variables",
            household_row | {"variables": {"household_net_income": True}},
        ),
        (
            run_calculations,
            "fk_household_run_calculations_simulation",
            _calculation(economy),
        ),
        (
            run_calculations,
            "ck_household_run_calculations_household",
            _calculation(economy, simulation_type="economy"),
        ),
        (
            run_calculations,
            "fk_household_run_calculations_run",
            _calculation(household, simulation_id=other_household["simulation"]),
        ),
        (
            run_calculations,
            "ck_household_run_calculations_variables",
            _calculation(household, variables=[]),
        ),
        (
            run_calculations,
            "ck_household_run_calculations_axes",
            _calculation(household, axes={"name": "employment_income"}),
        ),
        (
            run_calculations,
            "ck_household_run_calculations_key_version",
            _calculation(household, key_version=0),
        ),
        (
            run_calculations,
            "ck_household_run_calculations_calculation_key",
            _calculation(household, calculation_key="AB" * 32),
        ),
    ):
        with refused(session, match=constraint):
            add_row(session, model, **refused_values)

    add_row(
        session,
        run_variables,
        **household_row,
        variables=["household_net_income", "household_tax"],
    )
    stored = session.execute(
        select(col(run_variables.variables)).where(
            col(run_variables.simulation_run_id) == household["run"]
        )
    ).scalar_one()
    assert stored == ["household_net_income", "household_tax"]
    with refused(session, match="pk_household_run_variables"):
        add_row(session, run_variables, **household_row, variables=["household_tax"])


def test_a_household_run_has_one_unfailed_calculation_per_request(
    session: Session,
) -> None:
    """Identical requests join one calculation, and a failed one never counts.

    A succeeded or failed calculation has its completion time, and exactly a
    succeeded one has a result. Deleting the run, or its simulation, deletes
    its calculations and its variables.
    """
    run_calculations = v2_model(RUN_CALCULATIONS)
    run_variables = v2_model(RUN_VARIABLES)
    public_api_rows = insert_public_api_rows(session)
    household = _store_simulation_with_run(session, public_api_rows, "household")
    other_household = _store_simulation_with_run(session, public_api_rows, "household")

    add_row(session, run_calculations, **_calculation(household))
    with refused(session, match="uq_household_run_calculations_unfailed"):
        add_row(session, run_calculations, **_calculation(household))
    # Another request of the same run, and the same request of another run.
    add_row(
        session,
        run_calculations,
        **_calculation(household, calculation_key=OTHER_CALCULATION_KEY, axes=None),
    )
    add_row(session, run_calculations, **_calculation(other_household))
    # A failed calculation never counts.
    add_row(
        session,
        run_calculations,
        **_calculation(
            household,
            status="failed",
            error_message="household_failed: the calculation failed",
            completed_at=FINISHED_AT,
        ),
    )
    for constraint, refused_values in (
        (
            "ck_household_run_calculations_finished_completion",
            {"status": "failed", "error_message": "household_failed: failed"},
        ),
        (
            "ck_household_run_calculations_result_when_succeeded",
            {"status": "succeeded", "completed_at": FINISHED_AT},
        ),
        (
            "ck_household_run_calculations_result_when_succeeded",
            {"status": "running", "result": {"people": {}}},
        ),
    ):
        with refused(session, match=constraint):
            add_row(
                session,
                run_calculations,
                **_calculation(household, calculation_key="ef" * 32, **refused_values),
            )
    add_row(
        session,
        run_calculations,
        **_calculation(
            household,
            calculation_key="ef" * 32,
            status="succeeded",
            completed_at=FINISHED_AT,
            result={"people": {"you": {"household_net_income": {"2026": [0.0]}}}},
        ),
    )
    add_row(
        session,
        run_variables,
        simulation_run_id=household["run"],
        simulation_id=household["simulation"],
        variables=["household_net_income"],
    )
    add_row(
        session,
        run_variables,
        simulation_run_id=other_household["run"],
        simulation_id=other_household["simulation"],
        variables=["household_net_income"],
    )

    run_rows = col(run_calculations.simulation_run_id)
    assert _count(session, run_calculations, run_rows == household["run"]) == 4
    session.execute(
        delete(SimulationRun).where(col(SimulationRun.id) == household["run"])
    )
    session.execute(
        delete(Simulation).where(col(Simulation.id) == other_household["simulation"])
    )
    for model in (run_calculations, run_variables):
        assert _count(session, model) == 0, model.__tablename__


def _map_no_relationships(*_arguments: object, **_options: object) -> None:
    """Tell automap to map no relationship between the tables' classes."""


def _household_report_links(session: Session) -> type[Any]:
    """Map ``user_report_household_reports`` as the revision created it.

    SQLAlchemy's automap maps it, on a registry of its own, from what the
    database's Inspector describes inside the session's transaction.
    """
    revision_classes = automap_base()
    revision_classes.prepare(
        autoload_with=schema_inspector(session),
        reflection_options={"only": [HOUSEHOLD_REPORT_LINKS]},
        generate_relationship=_map_no_relationships,
    )
    links: type[Any] = revision_classes.classes[HOUSEHOLD_REPORT_LINKS]
    return links


def _store_saved_report(session: Session, user_id: UUID, country_id: str) -> UUID:
    """Store a user's saved row of an API v1 report output in ``country_id``.

    It is stored into the table as this revision has it: the head's
    ``UserReportAssociation`` has columns later revisions add.
    """
    saved_report_id = uuid4()
    add_row(
        session,
        stored_table_class(session, UserReportAssociation.__tablename__),
        id=saved_report_id,
        user_id=user_id,
        country_id=country_id,
        legacy_report_id=615,
    )
    return saved_report_id


def _store_user(session: Session) -> UUID:
    user_id = uuid4()
    add_row(session, User, id=user_id, user_type="unauthenticated")
    return user_id


def test_links_join_one_owners_saved_reports_in_one_country(
    session: Session,
) -> None:
    """A link joins two saved rows of one owner and country, at most once.

    Deleting either row deletes the link, and so does deleting the owner.
    """
    links = _household_report_links(session)
    owner = _store_user(session)
    other_user = _store_user(session)
    economy_row = _store_saved_report(session, owner, "us")
    household_row = _store_saved_report(session, owner, "us")
    second_household_row = _store_saved_report(session, owner, "us")
    uk_row = _store_saved_report(session, owner, "uk")
    other_users_row = _store_saved_report(session, other_user, "us")

    def link(parent: UUID, child: UUID, **values: object) -> dict[str, object]:
        return {
            "id": uuid4(),
            "user_report_id": parent,
            "household_user_report_id": child,
            "user_id": owner,
            "country_id": "us",
        } | values

    for constraint, refused_values in (
        # Another user's row, under the owner's and under the other user's ID.
        (
            "fk_user_report_household_reports_household_user_report",
            link(economy_row, other_users_row),
        ),
        (
            "fk_user_report_household_reports_user_report",
            link(economy_row, other_users_row, user_id=other_user),
        ),
        # A row of another country.
        (
            "fk_user_report_household_reports_household_user_report",
            link(economy_row, uk_row),
        ),
        (
            "fk_user_report_household_reports_user_report",
            link(economy_row, uk_row, country_id="uk"),
        ),
        ("ck_user_report_household_reports_two_rows", link(economy_row, economy_row)),
    ):
        with refused(session, match=constraint):
            add_row(session, links, **refused_values)

    add_row(session, links, **link(economy_row, household_row))
    add_row(session, links, **link(economy_row, second_household_row))
    with refused(session, match="uq_user_report_household_reports_link"):
        add_row(session, links, **link(economy_row, household_row))
    assert _count(session, links) == 2

    session.execute(
        delete(UserReportAssociation).where(
            col(UserReportAssociation.id) == household_row
        )
    )
    assert session.execute(
        select(col(links.household_user_report_id))
    ).scalars().all() == [second_household_row]
    session.execute(
        delete(UserReportAssociation).where(
            col(UserReportAssociation.id) == economy_row
        )
    )
    assert _count(session, links) == 0
    add_row(
        session,
        links,
        **link(_store_saved_report(session, owner, "us"), second_household_row),
    )
    session.execute(delete(User).where(col(User.id) == owner))
    assert _count(session, links) == 0


def test_signing_in_moves_links_with_their_saved_reports(session: Session) -> None:
    """Moving a browser's saved rows into an account moves their links too.

    Signing in to an account that already has a user moves each of the
    browser's saved rows to that user, one update per table. Each link names
    its rows together with their owner, so it takes the new owner with them.
    """
    links = _household_report_links(session)
    browser_user = _store_user(session)
    account_user = _store_user(session)
    economy_row = _store_saved_report(session, browser_user, "us")
    household_row = _store_saved_report(session, browser_user, "us")
    add_row(
        session,
        links,
        id=uuid4(),
        user_report_id=economy_row,
        household_user_report_id=household_row,
        user_id=browser_user,
        country_id="us",
    )

    reassign_user_associations(
        session, from_user_id=browser_user, to_user_id=account_user
    )

    assert session.execute(
        select(
            col(links.user_report_id),
            col(links.household_user_report_id),
            col(links.user_id),
        )
    ).all() == [(economy_row, household_row, account_user)]

"""Check the revision that adds ``user_report_user_households``, on disposable Postgres.

Revision 272001a4bb0f, on 52651be86d9d, adds ``user_report_user_households``:
each row links one user-household association to one society-wide
user-report association for one year, and names the household report
calculated for it (``report_id``) and that report's current run
(``current_report_run_id``). It drops D2 · 3a's
``user_report_household_reports``, which nothing read or wrote, and gives
``user_household_associations`` the unique constraint on ``(id, user_id,
country_id)`` that one of the new table's keys refers to. Nothing else
changes, and the downgrade restores the parent's schema.

A row names each association together with the row's owner and country, so
the database refuses a row that joins two owners' or two countries'
associations. Both keys cascade deletes and updates, and PostgreSQL checks
them when the transaction commits, so the tests of their refusals commit:
signing in to an account that already has a user moves the browser's
user-household associations and then its user-report associations, one
UPDATE each, and only after the second do both name the row's new owner.
Deleting either association, or the owner, deletes the row. The run must be
one of the report's runs, and a report or run that a row names can't be
deleted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import delete, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Household,
    Report,
    ReportRun,
    User,
    UserHouseholdAssociation,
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
from tests.integration.simulation_rows import add_row, refused, v2_model
from tests.integration.stored_report_rows import (
    CatalogRows,
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

# The revision before it: team reports, user-report associations with no user.
PREVIOUS_REVISION = "52651be86d9d"
USER_REPORT_USER_HOUSEHOLDS_REVISION = "272001a4bb0f"
LINKS = "user_report_user_households"
DROPPED_LINKS = "user_report_household_reports"
USER_HOUSEHOLDS = "user_household_associations"
USER_REPORT_KEY = "fk_user_report_user_households_user_report"
USER_HOUSEHOLD_KEY = "fk_user_report_user_households_user_household"
REPORT_KEY = "fk_user_report_user_households_report_id_reports"
RUN_KEY = "fk_user_report_user_households_current_report_run"
# A run names its report, so the run's key refuses whatever the report's key
# refuses; which of the two PostgreSQL checks first isn't fixed.
REPORT_OR_RUN_KEY = f"{REPORT_KEY}|{RUN_KEY}"
LINK_YEAR = 2026
VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}


def _revision_ids() -> set[str]:
    """Return the ID of every revision in API v2's Alembic chain."""
    scripts = ScriptDirectory.from_config(alembic_v2_config())
    return {script.revision for script in scripts.walk_revisions()}


def _schema_shape(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Reflect every table's columns, keys, unique constraints, indexes and checks.

    A key's shape includes whether it is deferrable and when it is checked.
    """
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
                        key["options"].get("deferrable"),
                        key["options"].get("initially"),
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


def _check_new_table(links: dict[str, Any]) -> None:
    """Check the new table's columns, keys, unique constraint, indexes and check."""
    assert links["columns"] == {
        "id": ("UUID", False, None),
        "created_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "updated_at": ("TIMESTAMP WITH TIME ZONE", False, "now()"),
        "user_report_id": ("UUID", False, None),
        "user_household_id": ("UUID", False, None),
        "user_id": ("UUID", False, None),
        "country_id": ("VARCHAR(2)", False, None),
        "year": ("INTEGER", False, None),
        "report_id": ("UUID", False, None),
        "current_report_run_id": ("UUID", False, None),
    }
    assert links["primary_key"] == ("id",)
    assert links["foreign_keys"] == {
        USER_REPORT_KEY: (
            ("user_report_id", "user_id", "country_id"),
            "user_report_associations",
            ("id", "user_id", "country_id"),
            "CASCADE",
            "CASCADE",
            True,
            "DEFERRED",
        ),
        USER_HOUSEHOLD_KEY: (
            ("user_household_id", "user_id", "country_id"),
            USER_HOUSEHOLDS,
            ("id", "user_id", "country_id"),
            "CASCADE",
            "CASCADE",
            True,
            "DEFERRED",
        ),
        REPORT_KEY: (("report_id",), "reports", ("id",), "RESTRICT", None, None, None),
        RUN_KEY: (
            ("current_report_run_id", "report_id"),
            "report_runs",
            ("id", "report_id"),
            "RESTRICT",
            None,
            None,
            None,
        ),
    }
    assert links["unique_constraints"] == {
        "uq_user_report_user_households_link": (
            "user_report_id",
            "user_household_id",
            "year",
        )
    }
    assert links["indexes"] == {
        f"ix_{LINKS}_{column}": ((column,), False, None)
        for column in ("user_household_id", "report_id", "current_report_run_id")
    }
    assert set(links["checks"]) == {"ck_user_report_user_households_year"}


def test_the_revision_replaces_the_link_table_and_downgrades_exactly(
    sessions: sessionmaker[Session],
) -> None:
    assert USER_REPORT_USER_HOUSEHOLDS_REVISION in _revision_ids()
    config = alembic_v2_config()
    command.upgrade(config, "head")
    command.downgrade(config, PREVIOUS_REVISION)
    parent = _schema_shape(sessions)
    command.upgrade(config, USER_REPORT_USER_HOUSEHOLDS_REVISION)
    revision = _schema_shape(sessions)
    command.downgrade(config, PREVIOUS_REVISION)
    downgraded = _schema_shape(sessions)

    assert DROPPED_LINKS in parent
    assert set(revision) == (set(parent) - {DROPPED_LINKS}) | {LINKS}
    assert sorted(
        table_name
        for table_name in set(parent) & set(revision)
        if revision[table_name] != parent[table_name]
    ) == [USER_HOUSEHOLDS]
    before, after = parent[USER_HOUSEHOLDS], revision[USER_HOUSEHOLDS]
    assert _added(before["unique_constraints"], after["unique_constraints"]) == {
        "uq_user_household_associations_id_user_country": (
            "id",
            "user_id",
            "country_id",
        )
    }
    for part in ("columns", "primary_key", "foreign_keys", "indexes", "checks"):
        assert after[part] == before[part], part
    _check_new_table(revision[LINKS])
    assert downgraded == parent


@dataclass(frozen=True)
class LinkRows:
    """Committed rows that link rows name, and the rows the refusals name.

    ``owner`` has two US user-report associations of an economy report
    (``user_report``, ``second_user_report``), two US user-household
    associations of a household (``user_household``,
    ``second_user_household``), and a UK one of each. ``household_report`` is
    a household report of that household, with its run ``household_run``;
    ``other_report_run`` is a run of another household report.
    ``other_owner`` has a US association of each kind, and ``account_user``
    has none: it is the account the owner's browser signs in to.
    """

    catalog: CatalogRows
    owner: UUID
    other_owner: UUID
    account_user: UUID
    user_report: UUID
    second_user_report: UUID
    user_household: UUID
    second_user_household: UUID
    uk_user_report: UUID
    uk_user_household: UUID
    other_owners_user_report: UUID
    other_owners_user_household: UUID
    household_report: UUID
    household_run: UUID
    other_report_run: UUID

    def link(self, **values: object) -> dict[str, object]:
        """Return the columns of a valid link row, with ``values`` in their place."""
        return {
            "id": uuid4(),
            "user_report_id": self.user_report,
            "user_household_id": self.user_household,
            "user_id": self.owner,
            "country_id": "us",
            "year": LINK_YEAR,
            "report_id": self.household_report,
            "current_report_run_id": self.household_run,
        } | values


def _store_user(session: Session) -> UUID:
    user_id = uuid4()
    add_row(session, User, id=user_id, user_type="unauthenticated")
    return user_id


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


def _store_user_report(
    session: Session, user_id: UUID, country_id: str, **report: object
) -> UUID:
    """Store a user-report association naming ``report``: a report or an API v1 one."""
    user_report_id = uuid4()
    add_row(
        session,
        UserReportAssociation,
        id=user_report_id,
        user_id=user_id,
        country_id=country_id,
        **report,
    )
    return user_report_id


def _store_user_household(
    session: Session, user_id: UUID, country_id: str, **household: object
) -> UUID:
    """Store a user-household association naming ``household``, an API v2 or v1 one."""
    user_household_id = uuid4()
    add_row(
        session,
        UserHouseholdAssociation,
        id=user_household_id,
        user_id=user_id,
        country_id=country_id,
        **household,
    )
    return user_household_id


def _store_link_rows(session: Session) -> LinkRows:
    """Store the users, associations, reports and runs ``LinkRows`` describes."""
    catalog = store_catalog(session, "us")
    economy = store_report(session, catalog)
    household_id = _store_household(session, catalog)
    household_report = store_report(session, catalog, household_id=household_id)
    other_report = store_report(session, catalog, household_id=household_id)
    owner, other_owner = _store_user(session), _store_user(session)
    settings = RunSettings(versions=VERSIONS)
    return LinkRows(
        catalog=catalog,
        owner=owner,
        other_owner=other_owner,
        account_user=_store_user(session),
        user_report=_store_user_report(
            session, owner, "us", report_id=economy.report_id
        ),
        second_user_report=_store_user_report(
            session, owner, "us", report_id=economy.report_id
        ),
        user_household=_store_user_household(
            session, owner, "us", household_id=household_id
        ),
        second_user_household=_store_user_household(
            session, owner, "us", household_id=household_id
        ),
        uk_user_report=_store_user_report(session, owner, "uk", legacy_report_id=615),
        uk_user_household=_store_user_household(
            session, owner, "uk", legacy_household_id=27
        ),
        other_owners_user_report=_store_user_report(
            session, other_owner, "us", report_id=economy.report_id
        ),
        other_owners_user_household=_store_user_household(
            session, other_owner, "us", household_id=household_id
        ),
        household_report=household_report.report_id,
        household_run=store_report_run(
            session, catalog, household_report, settings
        ).report_run_id,
        other_report_run=store_report_run(
            session, catalog, other_report, settings
        ).report_run_id,
    )


@pytest.fixture
def link_rows(sessions: sessionmaker[Session]) -> Iterator[LinkRows]:
    """Commit the rows link rows name, at head; delete them afterwards.

    Deleting the three users deletes their associations and every link row
    of them, so the reports, runs and household can then be deleted.
    """
    command.upgrade(alembic_v2_config(), "head")
    with sessions.begin() as session:
        rows = _store_link_rows(session)
    try:
        yield rows
    finally:
        with sessions.begin() as session:
            session.execute(
                delete(User).where(
                    col(User.id).in_([rows.owner, rows.other_owner, rows.account_user])
                )
            )
            delete_catalog(session, rows.catalog)


def _link_ids(session: Session, links: type[Any], rows: LinkRows) -> set[UUID]:
    """Return the IDs of the link rows that name ``rows``' household report."""
    return set(
        session.execute(
            select(col(links.id)).where(col(links.report_id) == rows.household_report)
        ).scalars()
    )


def test_the_database_refuses_a_link_to_another_run_a_missing_report_or_any_year(
    link_rows: LinkRows, sessions: sessionmaker[Session]
) -> None:
    """The run is one of the report's, the year is 1900 to 2200, and a link is unique.

    One user-household association is linked once a year under each
    user-report association.
    """
    links = v2_model(LINKS)
    rows = link_rows
    with sessions() as session:
        try:
            # Each write, with the constraint that refuses it.
            for constraint, refused_values in (
                # A run of another household report.
                (RUN_KEY, rows.link(current_report_run_id=rows.other_report_run)),
                # A report that doesn't exist.
                (REPORT_OR_RUN_KEY, rows.link(report_id=uuid4())),
                ("ck_user_report_user_households_year", rows.link(year=1899)),
                ("ck_user_report_user_households_year", rows.link(year=2201)),
            ):
                with refused(session, match=constraint):
                    add_row(session, links, **refused_values)

            accepted = [
                rows.link(),
                rows.link(year=1900),
                rows.link(year=2200),
                rows.link(user_report_id=rows.second_user_report),
                rows.link(user_household_id=rows.second_user_household),
            ]
            for values in accepted:
                add_row(session, links, **values)
            with refused(session, match="uq_user_report_user_households_link"):
                add_row(session, links, **rows.link())
            assert _link_ids(session, links, rows) == {
                values["id"] for values in accepted
            }
        finally:
            session.rollback()


def test_the_database_refuses_at_commit_a_link_of_two_owners_or_countries(
    link_rows: LinkRows, sessions: sessionmaker[Session]
) -> None:
    """Both associations have the link row's owner and country.

    The two keys are deferred: each insert is accepted, and its commit is
    refused.
    """
    links = v2_model(LINKS)
    rows = link_rows
    for constraint, refused_values in (
        # Another owner's association, named as the owner's.
        (
            USER_HOUSEHOLD_KEY,
            rows.link(user_household_id=rows.other_owners_user_household),
        ),
        (USER_REPORT_KEY, rows.link(user_report_id=rows.other_owners_user_report)),
        # The owner's association in another country, named as a US one.
        (USER_HOUSEHOLD_KEY, rows.link(user_household_id=rows.uk_user_household)),
        (USER_REPORT_KEY, rows.link(user_report_id=rows.uk_user_report)),
    ):
        with sessions() as session:
            add_row(session, links, **refused_values)
            assert _link_ids(session, links, rows) == {refused_values["id"]}
            with pytest.raises(IntegrityError, match=constraint):
                session.commit()

    accepted = rows.link()
    with sessions.begin() as session:
        add_row(session, links, **accepted)
    with sessions() as session:
        assert _link_ids(session, links, rows) == {accepted["id"]}


def test_deleting_an_association_or_its_owner_deletes_its_links(
    link_rows: LinkRows, sessions: sessionmaker[Session]
) -> None:
    links = v2_model(LINKS)
    rows = link_rows
    first = rows.link()
    under_second_user_report = rows.link(user_report_id=rows.second_user_report)
    of_second_user_household = rows.link(
        user_report_id=rows.second_user_report,
        user_household_id=rows.second_user_household,
    )
    with sessions() as session:
        try:
            for values in (first, under_second_user_report, of_second_user_household):
                add_row(session, links, **values)

            session.execute(
                delete(UserReportAssociation).where(
                    col(UserReportAssociation.id) == rows.user_report
                )
            )
            assert _link_ids(session, links, rows) == {
                under_second_user_report["id"],
                of_second_user_household["id"],
            }
            session.execute(
                delete(UserHouseholdAssociation).where(
                    col(UserHouseholdAssociation.id) == rows.user_household
                )
            )
            assert _link_ids(session, links, rows) == {of_second_user_household["id"]}
            session.execute(delete(User).where(col(User.id) == rows.owner))
            assert _link_ids(session, links, rows) == set()
        finally:
            session.rollback()


def test_a_linked_report_or_run_cannot_be_deleted(
    link_rows: LinkRows, sessions: sessionmaker[Session]
) -> None:
    links = v2_model(LINKS)
    rows = link_rows
    with sessions() as session:
        try:
            add_row(session, links, **rows.link())
            with refused(session, match=RUN_KEY):
                session.execute(
                    delete(ReportRun).where(col(ReportRun.id) == rows.household_run)
                )
            with refused(session, match=REPORT_OR_RUN_KEY):
                session.execute(
                    delete(Report).where(col(Report.id) == rows.household_report)
                )
            assert len(_link_ids(session, links, rows)) == 1
        finally:
            session.rollback()


def test_signing_in_moves_the_links_with_both_associations(
    link_rows: LinkRows, sessions: sessionmaker[Session]
) -> None:
    """Moving a browser's associations into an account moves their link rows.

    Moving the user-household associations alone gives the row the new owner
    through the update cascade, and the commit refuses it: the user-report
    association still has the old owner. Signing in moves the user-report
    associations too, one UPDATE per table, so the commit finds both keys
    valid.
    """
    links = v2_model(LINKS)
    rows = link_rows
    link = rows.link()
    with sessions.begin() as session:
        add_row(session, links, **link)

    with sessions() as session:
        session.execute(
            update(UserHouseholdAssociation)
            .where(col(UserHouseholdAssociation.user_id) == rows.owner)
            .values(user_id=rows.account_user)
        )
        moved_owner = session.execute(
            select(col(links.user_id)).where(col(links.id) == link["id"])
        ).scalar_one()
        assert moved_owner == rows.account_user
        with pytest.raises(IntegrityError, match=USER_REPORT_KEY):
            session.commit()

    with sessions.begin() as session:
        reassign_user_associations(
            session, from_user_id=rows.owner, to_user_id=rows.account_user
        )

    with sessions() as session:
        assert session.execute(
            select(
                col(links.user_report_id),
                col(links.user_household_id),
                col(links.user_id),
            ).where(col(links.id) == link["id"])
        ).all() == [(rows.user_report, rows.user_household, rows.account_user)]

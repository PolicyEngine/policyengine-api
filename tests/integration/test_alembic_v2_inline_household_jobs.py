"""Check the inline household jobs revision against disposable Postgres.

Revision b2d498bf5fa3, on the published reports revision 8c867f67f87f, lets a
``household_jobs`` row hold a calculation of a household that isn't stored,
as a ``/calculate`` caller's calculation is: ``household_id`` becomes
nullable, and the row keeps the situation and the parameter values it was
given in ``household_situation`` and ``policy_parameter_values``. Three checks
require exactly one of a household ID and a situation, the situation to be a
JSON object, and parameter values only on a row with a situation and no
stored policy. It changes no other table. The downgrade refuses while a job
without a household ID exists.

The rows are written as the disposable database's owner, except in the tests
that switch to the simulation service's, the Modal worker's or API v1's
runtime role.
"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from policyengine_api.data.v2.models import HouseholdJob, Policy
from policyengine_api.data.v2.privileges import declared_privileges
from tests.fixtures.database_sessions import (
    act_as,
    grant_declared_v2_privileges,
    schema_inspector,
)
from tests.fixtures.integration.alembic_v2 import alembic_v2_config
from tests.integration.alembic_version_rows import current_revision
from tests.integration.simulation_rows import (
    RUN_VERSIONS,
    PublicApiRows,
    add_row,
    delete_public_api_rows,
    insert_public_api_rows,
    refused,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles

PUBLISHED_REPORTS_REVISION = "8c867f67f87f"
INLINE_HOUSEHOLD_JOBS_REVISION = "b2d498bf5fa3"
ONE_HOUSEHOLD_SOURCE_CHECK = "ck_household_jobs_one_household_source"
SITUATION_OBJECT_CHECK = "ck_household_jobs_household_situation_object"
INLINE_POLICY_CHECK = "ck_household_jobs_inline_policy"
# A /calculate situation: plural keys, records keyed by name, groups listing
# their members.
SITUATION = {
    "people": {"you": {"age": {"2026": 40}, "employment_income": {"2026": 30000}}},
    "households": {
        "your household": {"members": ["you"], "state_name": {"2026": "CA"}}
    },
}
# A /calculate policy: each parameter's values by period.
PARAMETER_VALUES = {
    "gov.irs.credits.ctc.amount.base[0].amount": {"2026-01-01.2100-12-31": 3000}
}


def _schema_shape(sessions: sessionmaker[Session]) -> dict[str, dict[str, Any]]:
    """Reflect every table's columns, keys, indexes and checks, by name."""
    inspector = schema_inspector(sessions)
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
            "primary_key": inspector.get_pk_constraint(table_name),
            "foreign_keys": {
                key["name"]: (
                    tuple(key["constrained_columns"]),
                    key["referred_table"],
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
            },
            "checks": {
                check["name"]: check["sqltext"]
                for check in inspector.get_check_constraints(table_name)
            },
        }
        for table_name in inspector.get_table_names(schema="public")
        if table_name != "alembic_version"
    }


def _expected_after_the_revision(
    parent_shape: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Return the parent's schema with the inline household's columns and checks."""
    expected = deepcopy(parent_shape)
    jobs = expected["household_jobs"]
    column_type, _nullable, default = jobs["columns"]["household_id"]
    jobs["columns"]["household_id"] = (column_type, True, default)
    jobs["columns"]["household_situation"] = ("JSON", True, None)
    jobs["columns"]["policy_parameter_values"] = ("JSON", True, None)
    # Each condition as PostgreSQL prints it, which SQLAlchemy reflects.
    jobs["checks"][ONE_HOUSEHOLD_SOURCE_CHECK] = (
        "household_id IS NULL AND household_situation IS NOT NULL "
        "OR household_id IS NOT NULL AND household_situation IS NULL"
    )
    jobs["checks"][SITUATION_OBJECT_CHECK] = (
        "household_situation IS NULL "
        "OR json_typeof(household_situation) = 'object'::text"
    )
    jobs["checks"][INLINE_POLICY_CHECK] = (
        "policy_parameter_values IS NULL "
        "OR household_situation IS NOT NULL AND policy_id IS NULL"
    )
    return expected


@pytest.fixture
def sessions(
    v2_owner_sessions: sessionmaker[Session],
    managed_v2_roles: ManagedV2Roles,
    disposable_v2_database_url: str,
) -> Iterator[sessionmaker[Session]]:
    """Yield the owner's Session factories, leaving the database at the API v2 head.

    A downgrade below a later revision drops what that revision created, and
    the upgrade back creates it afresh, without the roles' grants, so they
    are granted again.
    """
    command.upgrade(alembic_v2_config(), "head")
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
    """Yield a Session at head whose writes are rolled back after the test."""
    with sessions() as owner_session:
        try:
            yield owner_session
        finally:
            owner_session.rollback()


@pytest.fixture
def public_api_rows(session: Session) -> PublicApiRows:
    """Store, as the owner, API v1's rows a household job names."""
    return insert_public_api_rows(session)


def _add_job(session: Session, rows: PublicApiRows, **values: object) -> UUID:
    """Insert a pending US household job; ``values`` add or replace its columns."""
    job_id = uuid4()
    add_row(
        session,
        HouseholdJob,
        **{
            "id": job_id,
            "country": "us",
            "year": 2026,
            "request_data": {},
            "tax_benefit_model_version_id": rows.version_id,
            "status": "pending",
            **RUN_VERSIONS,
            **values,
        },
    )
    return job_id


def _add_policy(session: Session, rows: PublicApiRows) -> UUID:
    policy_id = uuid4()
    add_row(
        session,
        Policy,
        id=policy_id,
        country_id="us",
        tax_benefit_model_id=rows.model_id,
        tax_benefit_model_version_id=rows.version_id,
        canonicalization_version=1,
        content_hash=uuid4().hex * 2,
    )
    return policy_id


def test_the_revision_changes_only_household_jobs(
    sessions: sessionmaker[Session],
) -> None:
    """Two nullable JSON columns, a nullable household ID and three checks.

    The downgrade gives back exactly the parent's schema.
    """
    config = alembic_v2_config()
    command.downgrade(config, PUBLISHED_REPORTS_REVISION)
    parent_shape = _schema_shape(sessions)

    command.upgrade(config, INLINE_HOUSEHOLD_JOBS_REVISION)

    assert _schema_shape(sessions) == _expected_after_the_revision(parent_shape)

    command.downgrade(config, PUBLISHED_REPORTS_REVISION)

    assert _schema_shape(sessions) == parent_shape


def test_a_job_written_as_the_releases_before_it_write_them_is_accepted(
    session: Session,
    public_api_rows: PublicApiRows,
    managed_v2_roles: ManagedV2Roles,
) -> None:
    """The simulation service still serving names a household and no new column.

    Its job passes the checks, and both new columns are SQL NULL.
    """
    policy_id = _add_policy(session, public_api_rows)
    act_as(session, managed_v2_roles.simulation_service)
    job_id = _add_job(
        session,
        public_api_rows,
        household_id=public_api_rows.household_id,
        policy_id=policy_id,
    )

    stored = session.execute(
        select(
            col(HouseholdJob.household_id),
            col(HouseholdJob.household_situation).is_(None),
            col(HouseholdJob.policy_parameter_values).is_(None),
        ).where(col(HouseholdJob.id) == job_id)
    ).one()

    assert tuple(stored) == (public_api_rows.household_id, True, True)


def test_a_job_with_a_situation_and_no_household_id_keeps_what_it_was_given(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    job_id = _add_job(
        session,
        public_api_rows,
        household_id=None,
        household_situation=SITUATION,
        policy_parameter_values=PARAMETER_VALUES,
    )

    stored = session.execute(
        select(
            col(HouseholdJob.household_id),
            col(HouseholdJob.household_situation),
            col(HouseholdJob.policy_parameter_values),
        ).where(col(HouseholdJob.id) == job_id)
    ).one()

    assert tuple(stored) == (None, SITUATION, PARAMETER_VALUES)


def test_a_job_of_a_stored_household_needs_no_situation(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    """API v1's model leaves both new columns SQL NULL on a stored household's job."""
    job = HouseholdJob(
        country="us",
        household_id=public_api_rows.household_id,
        year=2026,
        request_data={},
        tax_benefit_model_version_id=public_api_rows.version_id,
        **RUN_VERSIONS,
    )
    session.add(job)
    session.flush()

    without_situation = session.execute(
        select(sa.func.count())
        .select_from(HouseholdJob)
        .where(
            col(HouseholdJob.id) == job.id,
            col(HouseholdJob.household_situation).is_(None),
            col(HouseholdJob.policy_parameter_values).is_(None),
        )
    ).scalar_one()

    assert without_situation == 1


def test_a_job_with_neither_a_household_id_nor_a_situation_is_refused(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    with refused(session, match=ONE_HOUSEHOLD_SOURCE_CHECK):
        _add_job(session, public_api_rows, household_id=None)


def test_a_job_with_both_a_household_id_and_a_situation_is_refused(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    with refused(session, match=ONE_HOUSEHOLD_SOURCE_CHECK):
        _add_job(
            session,
            public_api_rows,
            household_id=public_api_rows.household_id,
            household_situation=SITUATION,
        )


@pytest.mark.parametrize(
    "situation",
    [sa.JSON.NULL, ["you"], "you", 40],
    ids=["json-null", "array", "string", "number"],
)
def test_a_situation_that_is_not_a_json_object_is_refused(
    session: Session, public_api_rows: PublicApiRows, situation: object
) -> None:
    with refused(session, match=SITUATION_OBJECT_CHECK):
        _add_job(
            session,
            public_api_rows,
            household_id=None,
            household_situation=situation,
        )


def test_parameter_values_on_a_stored_household_s_job_are_refused(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    with refused(session, match=INLINE_POLICY_CHECK):
        _add_job(
            session,
            public_api_rows,
            household_id=public_api_rows.household_id,
            policy_parameter_values=PARAMETER_VALUES,
        )


def test_parameter_values_with_a_stored_policy_are_refused(
    session: Session, public_api_rows: PublicApiRows
) -> None:
    policy_id = _add_policy(session, public_api_rows)

    with refused(session, match=INLINE_POLICY_CHECK):
        _add_job(
            session,
            public_api_rows,
            household_id=None,
            household_situation=SITUATION,
            policy_id=policy_id,
            policy_parameter_values=PARAMETER_VALUES,
        )


def test_the_simulation_service_writes_an_inline_job_that_api_v1_reads(
    session: Session,
    public_api_rows: PublicApiRows,
    managed_v2_roles: ManagedV2Roles,
) -> None:
    """The service's role inserts it; API v1's runtime role reads it back."""
    act_as(session, managed_v2_roles.simulation_service)
    job_id = _add_job(
        session,
        public_api_rows,
        household_id=None,
        household_situation=SITUATION,
        policy_parameter_values=PARAMETER_VALUES,
    )
    act_as(session, managed_v2_roles.runtime)

    stored = session.execute(
        select(
            col(HouseholdJob.household_situation),
            col(HouseholdJob.policy_parameter_values),
        ).where(col(HouseholdJob.id) == job_id)
    ).one()

    assert tuple(stored) == (SITUATION, PARAMETER_VALUES)


def test_the_modal_worker_deletes_a_finished_job_of_a_sent_household(
    session: Session,
    public_api_rows: PublicApiRows,
    managed_v2_roles: ManagedV2Roles,
) -> None:
    """A simulation service deploy that changes versions deletes such jobs.

    It runs as the Modal worker role, whose statement names only jobs with no
    household ID.
    """
    job_id = _add_job(
        session,
        public_api_rows,
        household_id=None,
        household_situation=SITUATION,
        status="succeeded",
        completed_at=sa.func.now(),
    )
    act_as(session, managed_v2_roles.modal_worker)

    deleted = session.execute(
        delete(HouseholdJob)
        .where(
            col(HouseholdJob.id) == job_id,
            col(HouseholdJob.household_id).is_(None),
            col(HouseholdJob.status).in_(["succeeded", "failed"]),
        )
        .returning(col(HouseholdJob.id))
    ).scalars()

    assert list(deleted) == [job_id]


def test_the_downgrade_refuses_while_a_job_has_no_household_id(
    sessions: sessionmaker[Session],
) -> None:
    """The parent revision requires a household ID, so the job blocks the downgrade.

    The refused downgrade leaves the database at the revision, with the job.
    Once the job is deleted, the downgrade goes through.
    """
    config = alembic_v2_config()
    # The fixture leaves the database at the head, which a later revision may
    # sit above, so the test first moves it down to this revision.
    command.downgrade(config, INLINE_HOUSEHOLD_JOBS_REVISION)
    with sessions() as session:
        rows = insert_public_api_rows(session)
        job_id = _add_job(
            session, rows, household_id=None, household_situation=SITUATION
        )
        session.commit()
    try:
        with pytest.raises(IntegrityError, match="household_id"):
            command.downgrade(config, PUBLISHED_REPORTS_REVISION)

        assert current_revision(sessions) == INLINE_HOUSEHOLD_JOBS_REVISION
        with sessions() as session:
            remaining = session.execute(
                select(col(HouseholdJob.household_situation)).where(
                    col(HouseholdJob.id) == job_id
                )
            ).scalar_one()
        assert remaining == SITUATION
    finally:
        with sessions() as session:
            session.execute(delete(HouseholdJob).where(col(HouseholdJob.id) == job_id))
            delete_public_api_rows(session, rows)
            session.commit()

    command.downgrade(config, PUBLISHED_REPORTS_REVISION)

    assert current_revision(sessions) == PUBLISHED_REPORTS_REVISION

"""The runtime's connections to a PostgreSQL database that refuses them.

The runtime's Session factories connect as a role that may hold one connection
at a time (PostgreSQL's ``CONNECTION LIMIT 1``), so a second client is refused
as the pooler refuses one above its limit. They need the disposable v2
PostgreSQL database (tests/integration/conftest.py).
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import Boolean, Integer, String, func, select, update
from sqlalchemy.dialects.postgresql import OID
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import registry
from sqlmodel import Field, SQLModel, col

from policyengine_api.data.v2 import database
from policyengine_api.data.v2.settings import (
    PostgresConnectionSettings,
    SupabaseTargetSettings,
    V2DatabaseSettings,
)
from tests.fixtures.database_sessions import (
    create_role,
    drop_role,
    sessions_without_listeners,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

SECONDS_HELD = 1.0
REQUESTS_AT_ONCE = 4


class PostgresRoleTable(SQLModel, registry=registry()):
    """The base of the role table's class, on a registry of its own."""


class PgAuthid(PostgresRoleTable, table=True):
    """PostgreSQL's table of roles, which only a superuser may change."""

    __tablename__ = "pg_authid"

    oid: int = Field(sa_type=OID, primary_key=True)
    rolname: str = Field(sa_type=String)
    rolcanlogin: bool = Field(sa_type=Boolean)
    rolconnlimit: int = Field(sa_type=Integer)
    rolpassword: str | None = Field(default=None, sa_type=String)


@pytest.fixture
def one_connection_role(v2_owner_sessions: sessionmaker[Session]) -> Iterator[str]:
    """Return a role with the owner's password that may hold one connection."""
    role = f"policyengine_connections_test_{uuid4().hex[:12]}"
    with v2_owner_sessions.begin() as session:
        create_role(session, role)
        owner_password = session.scalars(
            select(PgAuthid.rolpassword).where(
                col(PgAuthid.rolname) == func.current_user()
            )
        ).one()
        session.execute(
            update(PgAuthid)
            .where(col(PgAuthid.rolname) == role)
            .values(rolcanlogin=True, rolconnlimit=1, rolpassword=owner_password)
        )
    try:
        yield role
    finally:
        with v2_owner_sessions.begin() as session:
            drop_role(session, role)


@pytest.fixture
def runtime_settings(
    disposable_v2_database_url: str, one_connection_role: str
) -> Iterator[V2DatabaseSettings]:
    """Return the runtime's settings for the disposable database and that role."""
    database.close_v2_database()
    yield V2DatabaseSettings(
        connection=PostgresConnectionSettings(
            make_url(disposable_v2_database_url).set(username=one_connection_role)
        ),
        target=SupabaseTargetSettings(
            project_ref="abcdefghijklmnopqrst", environment="test"
        ),
    )
    database.close_v2_database()


@pytest.fixture(
    params=[database.get_v2_session_factory, database.get_v2_read_session_factory],
    ids=["sessions", "metadata read sessions"],
)
def runtime_sessions(
    request: pytest.FixtureRequest, runtime_settings: V2DatabaseSettings
) -> sessionmaker[Session]:
    """Return each of the runtime's Session factories in turn."""
    build: Callable[[V2DatabaseSettings], sessionmaker[Session]] = request.param
    return build(runtime_settings)


def test_a_read_waits_for_a_connection_another_client_holds(
    runtime_settings: V2DatabaseSettings, one_connection_role: str
) -> None:
    """The role's one connection is taken for a second; the read then succeeds."""
    held = threading.Event()

    def hold_the_only_connection() -> None:
        with (
            database.unpooled_v2_sessions(runtime_settings.connection.url) as other,
            other() as session,
        ):
            session.execute(select(func.current_user()))
            held.set()
            threading.Event().wait(SECONDS_HELD)

    holder = threading.Thread(target=hold_the_only_connection)
    holder.start()
    try:
        assert held.wait(timeout=10)
        with database.get_v2_session_factory(runtime_settings)() as session:
            reader = session.execute(select(func.current_user())).scalar_one()
    finally:
        holder.join()

    assert reader == one_connection_role


def test_a_read_takes_the_connection_another_request_gives_back(
    runtime_settings: V2DatabaseSettings, one_connection_role: str
) -> None:
    """Requests of one process share the one connection its role may hold.

    The first keeps it in the process's pool when it ends, so a refused request
    never gets another: each try has to look in the pool again.
    """
    sessions = database.get_v2_session_factory(runtime_settings)
    start_together = threading.Barrier(REQUESTS_AT_ONCE)

    def read(_request: int) -> str:
        start_together.wait()
        with sessions() as session:
            session.execute(select(func.pg_sleep(0.05)))
            return session.execute(select(func.current_user())).scalar_one()

    with ThreadPoolExecutor(REQUESTS_AT_ONCE) as requests:
        readers = list(requests.map(read, range(REQUESTS_AT_ONCE)))

    assert readers == [one_connection_role] * REQUESTS_AT_ONCE


def test_every_transaction_limits_its_statements_to_five_seconds(
    runtime_sessions: sessionmaker[Session],
) -> None:
    """Each of two transactions on one kept connection has the limit."""
    limits = []
    for _ in range(2):
        with runtime_sessions() as session:
            limits.append(
                session.execute(
                    select(func.current_setting("statement_timeout"))
                ).scalar_one()
            )

    assert limits == ["5s", "5s"]


def test_a_statement_above_the_limit_is_cancelled(
    monkeypatch: pytest.MonkeyPatch, runtime_sessions: sessionmaker[Session]
) -> None:
    monkeypatch.setattr(database, "DATABASE_TIMEOUT_SECONDS", 1)

    with (
        runtime_sessions() as session,
        pytest.raises(OperationalError, match="statement timeout"),
    ):
        session.execute(select(func.pg_sleep(3)))


def test_the_limit_ends_with_its_transaction(
    runtime_sessions: sessionmaker[Session],
) -> None:
    """The pooler gives the database connection to another client afterwards.

    The role may hold one connection, so both Sessions use the same one. The
    first commits, because a rollback would undo a setting of any length.
    """
    with runtime_sessions() as session:
        session.execute(select(func.current_user()))
        session.commit()

    with sessions_without_listeners(runtime_sessions)() as session:
        limit_afterwards = session.execute(
            select(func.current_setting("statement_timeout"))
        ).scalar_one()

    assert limit_afterwards == "0"


def test_a_savepoint_keeps_its_transactions_limit(
    runtime_sessions: sessionmaker[Session],
) -> None:
    """The transaction starts with a savepoint, which is then rolled back."""
    limit = select(func.current_setting("statement_timeout"))

    with runtime_sessions() as session:
        with session.begin_nested() as savepoint:
            in_savepoint = session.execute(limit).scalar_one()
            savepoint.rollback()
        after_savepoint = session.execute(limit).scalar_one()

    assert (in_savepoint, after_savepoint) == ("5s", "5s")


def test_commands_sessions_have_no_limit(
    runtime_settings: V2DatabaseSettings,
) -> None:
    """Catalog publication and migration run statements that take longer."""
    with (
        database.unpooled_v2_sessions(runtime_settings.connection.url) as sessions,
        sessions() as session,
    ):
        limit = session.execute(
            select(func.current_setting("statement_timeout"))
        ).scalar_one()

    assert limit == "0"


def test_a_repeated_statement_is_never_prepared(
    runtime_settings: V2DatabaseSettings,
) -> None:
    """A prepared statement stays on a database connection other clients use next.

    psycopg prepares a statement on its sixth use unless told not to.
    """
    prepared_statements = select(func.count()).select_from(
        func.pg_prepared_statement().table_valued("name", "statement")
    )

    with database.get_v2_session_factory(runtime_settings)() as session:
        counts = [session.execute(prepared_statements).scalar_one() for _ in range(8)]

    assert counts == [0] * 8

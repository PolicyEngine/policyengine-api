"""Tests for lazy process-owned v2 engine and SQLModel Session factories."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlmodel import Session, select

from policyengine_api.data.v1_models import Policy
from policyengine_api.data.v2 import database
from policyengine_api.data.v2.models import TaxBenefitModel
from policyengine_api.data.v2.settings import (
    V2_MIGRATION_DATABASE_URL,
    V2_RUNTIME_DATABASE_URL,
    V2_SUPABASE_ENVIRONMENT,
    V2_SUPABASE_PROJECT_REF,
    V2ConfigurationError,
    load_v2_migration_database_settings,
    load_v2_runtime_database_settings,
)
from tests.fixtures.database_sessions import sqlite_v1_sessions, sqlite_v2_sessions

# A PostgreSQL URL no test connects to: building an engine opens no connection.
UNCONNECTED_POSTGRES_URL = (
    "postgresql+psycopg://reader:test-password@127.0.0.1:5432/policyengine"
)

# The pooler's address as the runtime secret holds it: session mode's port.
POOLER_SESSION_MODE_URL = (
    "postgresql+psycopg://runtime.abcdefghijklmnopqrst:test-password@"
    "aws-0-us-east-2.pooler.supabase.com:5432/postgres?sslmode=require"
)


def _environment(*, username: str = "runtime") -> dict[str, str]:
    return {
        V2_SUPABASE_PROJECT_REF: "abcdefghijklmnopqrst",
        V2_SUPABASE_ENVIRONMENT: "test-foundation",
        V2_RUNTIME_DATABASE_URL: (
            f"postgresql+psycopg://{username}:test-password@db."
            "abcdefghijklmnopqrst.supabase.co:5432/postgres?sslmode=require"
        ),
        V2_MIGRATION_DATABASE_URL: (
            "postgresql+psycopg://migrator:test-password@db."
            "abcdefghijklmnopqrst.supabase.co:5432/postgres?sslmode=require"
        ),
    }


@pytest.fixture(autouse=True)
def _clear_v2_database_state() -> Iterator[None]:
    database.close_v2_database()
    yield
    database.close_v2_database()


def test_engine_construction_is_lazy_and_reused_without_connecting() -> None:
    settings = load_v2_runtime_database_settings(_environment())

    first = database._v2_engine(settings)
    second = database._v2_engine(settings)

    assert first is second
    assert first.url.drivername == "postgresql+psycopg"
    assert first.pool.checkedout() == 0


def test_engine_uses_one_timeout_for_pool_and_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit on a statement is set in each transaction, not when connecting.

    The pooler ignores a startup option, so the engine sends none.
    """
    settings = load_v2_runtime_database_settings(_environment())
    captured: dict[str, object] = {}

    create_engine = database.create_engine

    def capture_create_engine(url: URL, **options: Any) -> object:
        captured["url"] = url
        captured.update(options)
        return create_engine(url, **options)

    monkeypatch.setattr(database, "create_engine", capture_create_engine)

    database._build_v2_engine(settings)

    assert captured["url"] == settings.connection.url
    assert database.DATABASE_TIMEOUT_SECONDS == 5
    assert captured["pool_timeout"] == database.DATABASE_TIMEOUT_SECONDS
    assert captured["pool_pre_ping"] is True
    assert captured["connect_args"] == {
        "connect_timeout": database.DATABASE_TIMEOUT_SECONDS,
        "prepare_threshold": None,
    }


def test_the_runtime_engine_uses_transaction_mode() -> None:
    """The secret names the pooler's session mode; the engine takes the other.

    In transaction mode a kept connection holds a database connection only
    while a transaction runs.
    """
    settings = load_v2_runtime_database_settings(
        {**_environment(), V2_RUNTIME_DATABASE_URL: POOLER_SESSION_MODE_URL}
    )

    engine = database._v2_engine(settings)

    assert settings.connection.url.port == 5432
    assert engine.url.port == 6543
    assert engine.url.set(port=5432) == settings.connection.url


def test_the_runtime_engine_opens_connections_with_the_second_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = load_v2_runtime_database_settings(_environment())
    driver_connection = object()
    opened: list[object] = []

    def open_once(open_connection: Callable[[], object]) -> object:
        opened.append(open_connection())
        return opened[-1]

    monkeypatch.setattr(database, "open_with_retry", open_once)
    dialect = Mock()
    dialect.connect.return_value = driver_connection

    engine = database._v2_engine(settings)
    connection = database._open_v2_connection(
        dialect, None, ("address",), {"connect_timeout": 5}
    )

    assert event.contains(engine, "do_connect", database._open_v2_connection)
    assert connection is driver_connection
    assert opened == [driver_connection]
    dialect.connect.assert_called_once_with("address", connect_timeout=5)


def test_session_factory_builds_sqlmodel_sessions() -> None:
    settings = load_v2_runtime_database_settings(_environment())
    factory = database.get_v2_session_factory(settings)

    with factory() as session:
        assert isinstance(session, Session)
        assert session.bind is database._v2_engine(settings)


def test_process_engine_cannot_silently_change_target() -> None:
    first = load_v2_runtime_database_settings(_environment(username="runtime"))
    second = load_v2_runtime_database_settings(_environment(username="other-runtime"))
    database._v2_engine(first)

    with pytest.raises(V2ConfigurationError, match="different explicit target"):
        database._v2_engine(second)


def test_migration_credentials_are_not_selected_as_runtime_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = _environment()
    migration = load_v2_migration_database_settings(environment)
    for key, value in environment.items():
        if key != V2_RUNTIME_DATABASE_URL:
            monkeypatch.setenv(key, value)
    monkeypatch.delenv(V2_RUNTIME_DATABASE_URL, raising=False)

    with pytest.raises(V2ConfigurationError, match=V2_RUNTIME_DATABASE_URL):
        database._v2_engine()

    assert migration.connection.url.username == "migrator"


def test_forked_process_state_builds_a_new_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = load_v2_runtime_database_settings(_environment())
    parent_engine = database._v2_engine(settings)
    parent_pid = database._engine_state.engine_pid
    assert parent_pid is not None
    monkeypatch.setattr(database.os, "getpid", lambda: parent_pid + 1)

    child_engine = database._v2_engine(settings)

    assert child_engine is not parent_engine
    assert database._engine_state.engine_pid == parent_pid + 1


def test_read_sessions_share_the_runtime_engine() -> None:
    settings = load_v2_runtime_database_settings(_environment())

    read_factory = database.get_v2_read_session_factory(settings)

    with read_factory() as session:
        assert session.bind is database._v2_engine(settings)
    assert database.get_v2_read_session_factory(settings) is read_factory


def test_read_session_factory_is_rebuilt_with_the_engine() -> None:
    settings = load_v2_runtime_database_settings(_environment())
    first = database.get_v2_read_session_factory(settings)

    database.close_v2_database()

    assert database.get_v2_read_session_factory(settings) is not first


def test_read_sessions_refuse_to_write_rows() -> None:
    with sqlite_v2_sessions() as sessions:
        read_factory = database.build_v2_read_session_factory(sessions)

        with read_factory() as session:
            session.add(TaxBenefitModel(name="policyengine-test"))
            with pytest.raises(database.ReadOnlySessionError):
                session.flush()

        with sessions() as session:
            assert session.exec(select(TaxBenefitModel)).all() == []


@pytest.mark.parametrize(
    "unpooled_sessions",
    [database.unpooled_v2_sessions, database.unpooled_v2_read_only_sessions],
    ids=["read-write", "read-only"],
)
def test_unpooled_sessions_keep_no_pool_and_dispose_of_their_engine(
    monkeypatch: pytest.MonkeyPatch,
    unpooled_sessions: Callable[[str], AbstractContextManager[sessionmaker[Session]]],
) -> None:
    engine = Mock()
    engine_factory = Mock(return_value=engine)
    monkeypatch.setattr(database, "create_engine", engine_factory)

    with unpooled_sessions(UNCONNECTED_POSTGRES_URL) as sessions:
        assert sessions.kw["expire_on_commit"] is False
        assert issubclass(sessions.class_, Session)
        engine.dispose.assert_not_called()

    engine_factory.assert_called_once_with(UNCONNECTED_POSTGRES_URL, poolclass=NullPool)
    engine.dispose.assert_called_once_with()


def test_unpooled_read_only_sessions_make_every_transaction_read_only() -> None:
    """Every Session's engine has SQLAlchemy's ``postgresql_readonly`` option.

    With it, psycopg begins each of the engine's transactions READ ONLY, so
    PostgreSQL refuses any write the qualification commands might send.
    """
    with (
        database.unpooled_v2_read_only_sessions(UNCONNECTED_POSTGRES_URL) as sessions,
        sessions() as session,
    ):
        bind = session.bind
        assert bind is not None
        assert bind.get_execution_options().get("postgresql_readonly") is True


def test_schema_inspector_reads_a_plain_sqlalchemy_session_in_its_transaction() -> None:
    """A Session that isn't SQLModel's is read as a Session, not as a factory."""
    with sqlite_v1_sessions() as sessions, sessions() as session:
        assert isinstance(session, OrmSession)
        assert not isinstance(session, Session)

        inspector = database.v2_schema_inspector(session)

        assert Policy.__tablename__ in inspector.get_table_names()
        assert session.in_transaction()


def test_only_the_metadata_reader_opens_read_sessions() -> None:
    package = Path(database.__file__).parents[2]
    users = sorted(
        str(module.relative_to(package))
        for module in package.rglob("*.py")
        if module.name != "database.py"
        and (
            "get_v2_read_session_factory" in module.read_text(encoding="utf-8")
            or "build_v2_read_session_factory" in module.read_text(encoding="utf-8")
        )
    )

    assert users == ["fastapi_routes/dependencies.py"]
    dependencies_source = (package / "fastapi_routes/dependencies.py").read_text(
        encoding="utf-8"
    )
    reader_factory = dependencies_source.split(
        "def _default_v2_metadata_reader_factory"
    )[1].split("\ndef ")[0]
    assert "get_v2_read_session_factory" in reader_factory
    assert dependencies_source.count("get_v2_read_session_factory") == 2

"""Lazy, process-owned SQLModel engine and Session configuration for API v2."""

from __future__ import annotations

import atexit
import os
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Any

from sqlalchemy import event, func, inspect, select, true
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, QueuePool
from sqlmodel import Session, create_engine
from typing_extensions import override

from policyengine_api.data.v2.connection_opening import open_with_retry
from policyengine_api.data.v2.settings import (
    V2ConfigurationError,
    V2DatabaseSettings,
    load_v2_runtime_database_settings,
    transaction_mode_url,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy import Engine
    from sqlalchemy.engine import URL, Connection, Inspector
    from sqlalchemy.orm import SessionTransaction
    from sqlalchemy.pool import PoolProxiedConnection

DATABASE_POOL_RECYCLE_SECONDS = 1800
DATABASE_POOL_SIZE = 5
DATABASE_POOL_MAX_OVERFLOW = 5
DATABASE_TIMEOUT_SECONDS = 5


@dataclass
class _V2EngineState:
    """The process-owned v2 engine and Session factories.

    ``engine_pid`` is the ID of the process that created the engine, and
    ``engine_url_fingerprint`` identifies its target. ``_state_lock`` guards
    every field, and a forked child discards the state it inherits.
    """

    engine: Engine | None = None
    engine_pid: int | None = None
    engine_url_fingerprint: tuple[object, ...] | None = None
    session_factory: sessionmaker[Session] | None = None
    read_session_factory: sessionmaker[Session] | None = None


_state_lock = Lock()
_engine_state = _V2EngineState()


def _url_fingerprint(settings: V2DatabaseSettings) -> tuple[object, ...]:
    """Build a private comparison value that is never rendered or logged."""
    url = settings.connection.url
    return (
        url.drivername,
        url.username,
        url.password,
        url.host,
        url.port,
        url.database,
        tuple(sorted(url.query.items())),
        settings.target.project_ref,
        settings.target.environment,
    )


class _RetryingQueuePool(QueuePool):
    """The runtime engine's pool, which tries again after a refused connection.

    Each try starts with the pool's idle connections, because another request
    may have given one back since the last. It opens a connection when there is
    none, or when the idle one it gets was lost and has to be opened again.
    """

    @override
    def connect(self) -> PoolProxiedConnection:
        """Return a pooled connection, trying again when one is refused."""
        return open_with_retry(super().connect)


def _build_v2_engine(settings: V2DatabaseSettings) -> Engine:
    """Construct an unconnected SQLModel engine for an explicit v2 target.

    It connects in the pooler's transaction mode, where each transaction can
    run on another database connection. psycopg therefore prepares no
    statements, and the limit on a statement's time is set in each transaction
    (``_limit_statement_time``): the pooler ignores a startup option.
    """
    return create_engine(
        transaction_mode_url(settings.connection.url),
        poolclass=_RetryingQueuePool,
        pool_pre_ping=True,
        pool_recycle=DATABASE_POOL_RECYCLE_SECONDS,
        pool_size=DATABASE_POOL_SIZE,
        max_overflow=DATABASE_POOL_MAX_OVERFLOW,
        pool_timeout=DATABASE_TIMEOUT_SECONDS,
        connect_args={
            "connect_timeout": DATABASE_TIMEOUT_SECONDS,
            "prepare_threshold": None,
        },
    )


def _limit_statement_time(
    _session: OrmSession, transaction: SessionTransaction, connection: Connection
) -> None:
    """Cancel any statement of this transaction that runs too long.

    The setting ends with the transaction, so the database connection's next
    client doesn't get it. A savepoint keeps its transaction's setting. A
    Session can't run a statement while it begins, so another one does, inside
    the same transaction. Its join mode leaves that transaction, and any
    savepoint open in it, as they are when it closes.
    """
    if transaction.nested:
        return
    # set_config's third argument, true, keeps the setting to the transaction,
    # as SET LOCAL does.
    limit = func.set_config(
        "statement_timeout", str(DATABASE_TIMEOUT_SECONDS * 1_000), true()
    )
    with Session(
        bind=connection, join_transaction_mode="rollback_only"
    ) as limit_session:
        limit_session.execute(select(limit))


def build_v2_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a factory whose ordinary sessions are SQLModel Sessions."""
    return sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


def _runtime_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a factory whose sessions limit the time each statement runs.

    For requests. Commands such as catalog publication and migration run
    statements that take longer, and use the other factories.
    """
    factory = build_v2_session_factory(engine)
    event.listen(factory, "after_begin", _limit_statement_time)
    return factory


class ReadOnlySessionError(RuntimeError):
    """Raised when code tries to write rows through a v2 read session."""


def _refuse_flush(*_flush_arguments: object) -> None:
    msg = "v2 read sessions do not write rows"
    raise ReadOnlySessionError(msg)


def build_v2_read_session_factory(
    session_factory: sessionmaker[Session],
) -> sessionmaker[Session]:
    """Build a factory of Sessions for v2 metadata reads, which write no rows.

    The sessions share ``session_factory``'s engine. Their reads run in a
    transaction, because the limit on a statement's time holds only inside one.
    Only the metadata reader uses them: each of its reads is one statement on a
    published catalog version.
    After publication the version's row changes only in its time-period
    options, its ``catalog_last_published_at`` (set by each publication of it),
    its ``catalog_values_pruned_at`` (set by pruning, cleared by restoration)
    and its ``spm_availability`` (recorded once after publishing it), and its
    other rows only when pruning deletes its current-law values, tree rows and
    search file, which restoration writes back identically. A read that finds
    none of those rows reads ``catalog_values_pruned_at`` again, so no common
    snapshot is needed. The sessions refuse to flush added or changed rows;
    statements passed directly to ``execute`` are not checked, so they must
    stay reads.
    """
    engine: Engine = session_factory.kw["bind"]
    return _read_session_factory(engine)


def _read_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build the read Session factory on ``engine``, as described above."""
    factory = _runtime_session_factory(engine)
    event.listen(factory, "before_flush", _refuse_flush)
    return factory


@contextmanager
def _unpooled_sessions(
    url: str | URL, build_factory: Callable[[Engine], sessionmaker[Session]]
) -> Iterator[sessionmaker[Session]]:
    """Yield ``build_factory``'s Session factories on a new engine for ``url``.

    The engine keeps no connection pool, so no connection outlives its
    Session, and is disposed of on exit.
    """
    engine = create_engine(url, poolclass=NullPool)
    try:
        yield build_factory(engine)
    finally:
        engine.dispose()


@contextmanager
def unpooled_v2_sessions(url: str | URL) -> Iterator[sessionmaker[Session]]:
    """Yield v2 Session factories for one command's work on the database at ``url``.

    For commands that run once, such as catalog initialization and privilege
    reconciliation, given ``V2DatabaseSettings.connection.url`` or
    ``V2AlembicSettings.url``. Their engine keeps no connection pool, so no
    connection outlives its Session, and is disposed of on exit.
    """
    with _unpooled_sessions(url, build_v2_session_factory) as sessions:
        yield sessions


def _build_read_only_session_factory(engine: Engine) -> sessionmaker[Session]:
    return build_v2_session_factory(engine.execution_options(postgresql_readonly=True))


@contextmanager
def unpooled_v2_read_only_sessions(url: str | URL) -> Iterator[sessionmaker[Session]]:
    """Yield v2 Session factories whose transactions are all READ ONLY.

    For the migration qualification commands, which only read: PostgreSQL
    refuses any write in their transactions (psycopg's read-only mode, set
    through SQLAlchemy's ``postgresql_readonly`` option). Like
    ``unpooled_v2_sessions``, the engine keeps no pool.
    """
    with _unpooled_sessions(url, _build_read_only_session_factory) as sessions:
        yield sessions


def v2_schema_inspector(source: OrmSession | sessionmaker[Any]) -> Inspector:
    """Return SQLAlchemy's Inspector of the v2 database a Session or factory uses.

    Any SQLAlchemy ORM Session counts as a Session, SQLModel's included. A
    Session's Inspector reads the schema inside the Session's transaction, as
    the migration target checks need.
    """
    bind = source.connection() if isinstance(source, OrmSession) else source.kw["bind"]
    inspector: Inspector = inspect(bind)
    return inspector


def _discard_inherited_state(current_pid: int) -> None:
    """Drop pool state inherited through a process fork without touching parent FDs."""
    if _engine_state.engine is not None:
        _engine_state.engine.dispose(close=False)
    _engine_state.engine = None
    _engine_state.engine_pid = current_pid
    _engine_state.engine_url_fingerprint = None
    _engine_state.session_factory = None
    _engine_state.read_session_factory = None


def _v2_engine(settings: V2DatabaseSettings | None = None) -> Engine:
    """Return the one lazy v2 runtime engine owned by this process."""
    current_pid = os.getpid()
    with _state_lock:
        if (
            _engine_state.engine_pid is not None
            and _engine_state.engine_pid != current_pid
        ):
            _discard_inherited_state(current_pid)

        selected_settings = settings or load_v2_runtime_database_settings()
        fingerprint = _url_fingerprint(selected_settings)
        if _engine_state.engine is not None:
            if fingerprint != _engine_state.engine_url_fingerprint:
                msg = (
                    "the process-owned v2 engine is already bound to a different "
                    "explicit target"
                )
                raise V2ConfigurationError(msg)
            return _engine_state.engine

        _engine_state.engine = _build_v2_engine(selected_settings)
        _engine_state.engine_pid = current_pid
        _engine_state.engine_url_fingerprint = fingerprint
        return _engine_state.engine


def get_v2_session_factory(
    settings: V2DatabaseSettings | None = None,
) -> sessionmaker[Session]:
    """Return the process-owned SQLModel Session factory without opening a session."""
    engine = _v2_engine(settings)
    with _state_lock:
        if _engine_state.session_factory is None:
            _engine_state.session_factory = _runtime_session_factory(engine)
        return _engine_state.session_factory


def get_v2_read_session_factory(
    settings: V2DatabaseSettings | None = None,
) -> sessionmaker[Session]:
    """Return the process-owned read-only Session factory without opening one.

    See ``build_v2_read_session_factory``.
    """
    engine = _v2_engine(settings)
    with _state_lock:
        if _engine_state.read_session_factory is None:
            _engine_state.read_session_factory = _read_session_factory(engine)
        return _engine_state.read_session_factory


def close_v2_database() -> None:
    """Dispose this process's v2 pool and forget its lazy configuration."""
    with _state_lock:
        if _engine_state.engine is not None:
            _engine_state.engine.dispose()
        _engine_state.engine = None
        _engine_state.engine_pid = None
        _engine_state.engine_url_fingerprint = None
        _engine_state.session_factory = None
        _engine_state.read_session_factory = None


atexit.register(close_v2_database)

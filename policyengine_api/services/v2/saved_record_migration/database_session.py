"""Database session lifetimes of the one-time saved-record migration.

The API v2 database is written in one short transaction per saved
record, and read in transactions that commit nothing. API v1's database is only
read, in transactions that are always rolled back.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session as OrmSession
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session


class SavedRecordMigrationDatabaseSession:
    """Open the API v2 database's reads and transactions for the migration."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        """Use ``session_factory``, the runtime role's, to open every session."""
        self._session_factory = session_factory

    @contextmanager
    def read(self) -> Iterator[Session]:
        """Yield a session whose transaction is rolled back on exit."""
        with self._session_factory() as session:
            transaction = session.begin()
            try:
                yield session
            finally:
                transaction.rollback()

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Yield a session whose transaction commits on exit and rolls back on error."""
        with self._session_factory.begin() as session:
            yield session


class V1RecordDatabaseSession:
    """Open API v1 transactions that are always rolled back and closed."""

    def __init__(self, session_factory: sessionmaker[OrmSession]) -> None:
        """Use ``session_factory``, the API v1 database's, to open every session."""
        self._session_factory = session_factory

    @contextmanager
    def read(self) -> Iterator[OrmSession]:
        """Yield an API v1 session whose transaction is rolled back on exit."""
        with self._session_factory() as session:
            transaction = session.begin()
            try:
                yield session
            finally:
                transaction.rollback()

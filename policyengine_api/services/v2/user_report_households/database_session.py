"""Database session lifetime management for the user-report household links."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session


class UserReportHouseholdDatabaseSession:
    """Open the transactions the user-report household link service runs in."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        """Use ``session_factory`` to open every session."""
        self._session_factory = session_factory

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Yield a session whose transaction commits on exit and rolls back on error."""
        with self._session_factory.begin() as session:
            yield session

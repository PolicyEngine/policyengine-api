"""Open connections to API v2's database, and say why one could not be opened.

Supabase's pooler and PostgreSQL both refuse a new client while too many are
connected. Another request of the process may give its connection back, or
another client may disconnect, so such a refusal is tried again for up to
``RETRY_SECONDS``. Any other failure is raised at once, because waiting doesn't
change it.

Each failure has one ``ConnectionFailureReason``, found by looking for fixed
phrases in the driver's message: a connection that was never opened carries no
SQLSTATE. Two runtime events say what happened:

- ``v2_database_connection_retried`` (WARNING): a later try succeeded;
- ``v2_database_connection_failed`` (ERROR): none did, and the error is raised.

Each has ``database.connection_failure`` (the reason), ``failure_category``
(the reason again: the scheduled error-issue job groups events by it) and
``database.connection_attempts``. Neither holds the driver's message, which can
name hosts, addresses, roles and credentials. Recording an event never changes
what ``open_with_retry`` returns or raises.

SQLAlchemy sends statements of its own before it hands out a connection: the
liveness check, and on a process's first connection its initialization. One
that fails counts as a connection that could not be opened.
"""

from __future__ import annotations

import contextlib
import random
import re
import time
from enum import StrEnum
from typing import TYPE_CHECKING, TypeVar

from sqlalchemy.exc import TimeoutError as PoolTimeoutError

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ConnectionFailureReason", "connection_failure_reason", "open_with_retry"]

ConnectionT = TypeVar("ConnectionT")

RETRY_SECONDS = 5.0
"""How long a refused connection is tried again, from the first try."""
FIRST_WAIT_SECONDS = (0.1, 0.5)
"""The shortest and longest first wait. Both double after each try."""
LONGEST_WAIT_SECONDS = 1.0

_random_numbers = random.SystemRandom()

CONNECTION_RETRIED_EVENT = "v2_database_connection_retried"
CONNECTION_FAILED_EVENT = "v2_database_connection_failed"


class ConnectionFailureReason(StrEnum):
    """Why a connection could not be opened. Events hold only these values."""

    CLIENT_LIMIT_REACHED = "client_limit_reached"
    CREDENTIALS_REFUSED = "credentials_refused"
    HOST_NOT_FOUND = "host_not_found"
    TIMED_OUT = "timed_out"
    REFUSED_BY_HOST = "refused_by_host"
    TLS_FAILED = "tls_failed"
    UNRECOGNISED = "unrecognised"


# Phrases of the pooler's, PostgreSQL's, libpq's and psycopg's messages. The
# first reason with a phrase in the message is returned.
_REASON_PHRASES: tuple[tuple[ConnectionFailureReason, tuple[str, ...]], ...] = (
    (
        ConnectionFailureReason.CLIENT_LIMIT_REACHED,
        (
            r"max clients reached",
            r"max client connections reached",
            r"too many connections",
            r"too many clients",
            r"remaining connection slots are reserved",
        ),
    ),
    (
        ConnectionFailureReason.CREDENTIALS_REFUSED,
        (
            r"password authentication failed",
            r"too many authentication failures",
            r"tenant/user .* not found",
            r"user not found",
            r"no pg_hba\.conf entry",
            r"pg_hba\.conf rejects connection",
            r"is not permitted to log in",
            r'(role|database) ".*" does not exist',
        ),
    ),
    (
        ConnectionFailureReason.HOST_NOT_FOUND,
        (r"failed to resolve host", r"could not translate host name"),
    ),
    (
        ConnectionFailureReason.TIMED_OUT,
        (r"timeout expired", r"timed out", r"unable to check out connection"),
    ),
    (ConnectionFailureReason.REFUSED_BY_HOST, (r"connection refused",)),
    (
        ConnectionFailureReason.TLS_FAILED,
        (
            r"certificate",
            r"does not support ssl",
            r"ssl connection is required",
            # libpq names SSL whenever an encrypted connection ends, so a
            # connection that the server closed isn't a failure of TLS.
            r"ssl error: (?!unexpected eof)",
        ),
    ),
)


def connection_failure_reason(error: BaseException) -> ConnectionFailureReason:
    """Return why a connection could not be opened, from the error's message.

    The message itself is never returned, recorded or kept.
    """
    message = str(error)
    for reason, phrases in _REASON_PHRASES:
        if any(re.search(phrase, message, re.IGNORECASE) for phrase in phrases):
            return reason
    return ConnectionFailureReason.UNRECOGNISED


def open_with_retry(open_connection: Callable[[], ConnectionT]) -> ConnectionT:
    """Return ``open_connection``'s connection, trying a refused one again.

    Only ``CLIENT_LIMIT_REACHED`` is tried again, after a random wait that
    grows with each try, so that requests refused together don't come back
    together. The last try is at ``RETRY_SECONDS``, and its error is raised.
    A pool whose connections all stayed in use raises ``PoolTimeoutError``
    after a wait of its own. It opened no connection, so no event is recorded.
    """
    deadline = time.monotonic() + RETRY_SECONDS
    shortest_wait, longest_wait = FIRST_WAIT_SECONDS
    attempts = 0
    refusal: ConnectionFailureReason | None = None
    while True:
        attempts += 1
        try:
            connection = open_connection()
        except PoolTimeoutError:
            raise
        except Exception as error:
            reason = connection_failure_reason(error)
            seconds_left = deadline - time.monotonic()
            if (
                reason is not ConnectionFailureReason.CLIENT_LIMIT_REACHED
                or seconds_left <= 0
            ):
                _record(CONNECTION_FAILED_EVENT, "ERROR", reason, attempts)
                raise
            refusal = reason
        else:
            if refusal is not None:
                _record(CONNECTION_RETRIED_EVENT, "WARNING", refusal, attempts)
            return connection
        wait = _random_numbers.uniform(shortest_wait, longest_wait)
        time.sleep(min(wait, seconds_left))
        shortest_wait = min(shortest_wait * 2, LONGEST_WAIT_SECONDS)
        longest_wait = min(longest_wait * 2, LONGEST_WAIT_SECONDS)


def _record(
    event_name: str, severity: str, reason: ConnectionFailureReason, attempts: int
) -> None:
    """Record one event; recording never changes the connection's result."""
    with contextlib.suppress(Exception):
        from policyengine_api import (  # noqa: PLC0415  # importing it builds the process-wide runtime, which importing the database module alone must not
            observability,
        )

        observability.get_runtime().event(
            event_name,
            severity=severity,
            attributes={
                "database.connection_failure": reason.value,
                "database.connection_attempts": attempts,
                "failure_category": reason.value,
            },
        )

"""Opening a connection to API v2's database: second tries, reasons and events.

A connection refused because too many clients are connected is tried again for
up to five seconds; any other failure is raised at once. Each failure has one
reason from a fixed list, taken from phrases in the driver's message, and one
runtime event says that a later try succeeded or that none did. No event holds
the message, which can name hosts, addresses, roles and credentials.

The tests replace the module's clock, so they never wait, and record events
through a runtime with the process runtime's settings whose records go to a
list.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
from policyengine_observability import CustomLogDestination, OTelConfig, configure
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from policyengine_api import observability
from policyengine_api.data.v2 import connection_opening
from policyengine_api.data.v2.connection_opening import (
    ConnectionFailureReason,
    connection_failure_reason,
    open_with_retry,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

RETRIED_EVENT = "v2_database_connection_retried"
FAILED_EVENT = "v2_database_connection_failed"
SERVER = 'connection to server at "10.12.0.7", port 6543 failed: '
CLIENT_LIMIT_MESSAGE = (
    f"{SERVER}FATAL:  (EMAXCONNSESSION) max clients reached in session mode - "
    "max clients are limited to pool_size: 15"
)
WRONG_PASSWORD_MESSAGE = (
    f"{SERVER}FATAL:  password authentication failed for user "
    '"reader.private-project" (password hunter2, pooler.example.internal)'
)
SENSITIVE_TEXT = (
    "10.12.0.7",
    "hunter2",
    "pooler.example.internal",
    "reader.private-project",
    "max clients reached",
    "password authentication failed",
)


class Clock:
    """A clock that moves only when the code sleeps or an attempt takes time."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.waits: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


class Opener:
    """Fail with each given error in turn, then return a connection."""

    def __init__(self, *errors: Exception) -> None:
        self.connection = object()
        self.errors = list(errors)
        self.attempts = 0

    def __call__(self) -> object:
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.connection


class RecordList:
    """A runtime destination that keeps every record it is given."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(record)

    def connection_events(self) -> list[dict[str, Any]]:
        return [
            record
            for record in self.records
            if record.get("event.name") in {RETRIED_EVENT, FAILED_EVENT}
        ]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replace the module's clock, so a test never waits."""
    replacement = Clock()
    monkeypatch.setattr(connection_opening, "time", replacement)
    return replacement


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> Iterator[RecordList]:
    """Record events through a runtime with the process runtime's settings."""
    record_list = RecordList()
    process_config = observability.get_runtime().config
    runtime = configure(
        replace(
            process_config,
            logging=replace(
                process_config.logging,
                destinations=(
                    CustomLogDestination(
                        name="test-records",
                        writer_factory=lambda: record_list,
                        delivery="inline",
                    ),
                ),
            ),
            otel=OTelConfig(enabled=False),
        )
    )
    monkeypatch.setattr(observability, "get_runtime", lambda: runtime)
    try:
        yield record_list
    finally:
        runtime.shutdown()


def _refused(message: str = CLIENT_LIMIT_MESSAGE) -> psycopg.OperationalError:
    return psycopg.OperationalError(message)


def _assert_nothing_sensitive(record: dict[str, Any]) -> None:
    written = repr(record)
    for text in SENSITIVE_TEXT:
        assert text not in written


def test_a_refused_connection_is_tried_again(
    clock: Clock, recorded: RecordList
) -> None:
    opener = Opener(_refused(), _refused())

    connection = open_with_retry(opener)

    assert connection is opener.connection
    assert opener.attempts == 3
    first_wait, second_wait = clock.waits
    assert 0.1 <= first_wait <= 0.5
    assert 0.2 <= second_wait <= 1
    [event] = recorded.connection_events()
    assert event["event.name"] == RETRIED_EVENT
    assert event["severity"] == "WARNING"
    assert event["attributes"]["database.connection_failure"] == "client_limit_reached"
    assert event["attributes"]["database.connection_attempts"] == 3
    _assert_nothing_sensitive(event)


def test_a_connection_that_opens_at_once_waits_and_records_nothing(
    clock: Clock, recorded: RecordList
) -> None:
    opener = Opener()

    assert open_with_retry(opener) is opener.connection

    assert opener.attempts == 1
    assert clock.waits == []
    assert recorded.connection_events() == []


def test_a_connection_refused_for_five_seconds_raises_the_last_error(
    clock: Clock, recorded: RecordList
) -> None:
    started = clock.now
    errors = [_refused(f"{CLIENT_LIMIT_MESSAGE} ({number})") for number in range(100)]
    opener = Opener(*errors)

    with pytest.raises(psycopg.OperationalError) as raised:
        open_with_retry(opener)

    assert clock.now - started == pytest.approx(5)
    assert raised.value is errors[opener.attempts - 1]
    assert 6 <= opener.attempts <= 12
    assert all(wait <= 1 for wait in clock.waits)
    [event] = recorded.connection_events()
    assert event["event.name"] == FAILED_EVENT
    assert event["severity"] == "ERROR"
    assert event["attributes"]["database.connection_failure"] == "client_limit_reached"
    assert event["attributes"]["failure_category"] == "client_limit_reached"
    assert event["attributes"]["database.connection_attempts"] == opener.attempts
    _assert_nothing_sensitive(event)


def test_another_failure_is_raised_at_once(clock: Clock, recorded: RecordList) -> None:
    error = _refused(WRONG_PASSWORD_MESSAGE)
    opener = Opener(error)

    with pytest.raises(psycopg.OperationalError) as raised:
        open_with_retry(opener)

    assert raised.value is error
    assert opener.attempts == 1
    assert clock.waits == []
    [event] = recorded.connection_events()
    assert event["event.name"] == FAILED_EVENT
    assert event["attributes"]["database.connection_failure"] == "credentials_refused"
    assert event["attributes"]["database.connection_attempts"] == 1
    _assert_nothing_sensitive(event)


def test_another_failure_after_a_refusal_is_raised_at_once(
    clock: Clock, recorded: RecordList
) -> None:
    error = _refused(WRONG_PASSWORD_MESSAGE)
    opener = Opener(_refused(), error)

    with pytest.raises(psycopg.OperationalError) as raised:
        open_with_retry(opener)

    assert raised.value is error
    assert len(clock.waits) == 1
    [event] = recorded.connection_events()
    assert event["event.name"] == FAILED_EVENT
    assert event["attributes"]["database.connection_failure"] == "credentials_refused"
    assert event["attributes"]["database.connection_attempts"] == 2


def test_a_full_pool_is_not_a_failed_connection(
    clock: Clock, recorded: RecordList
) -> None:
    """The pool has waited its own five seconds, and opened nothing."""
    error = PoolTimeoutError("QueuePool limit reached, connection timed out")
    opener = Opener(error)

    with pytest.raises(PoolTimeoutError) as raised:
        open_with_retry(opener)

    assert raised.value is error
    assert opener.attempts == 1
    assert clock.waits == []
    assert recorded.connection_events() == []


def test_a_failing_event_runtime_changes_no_answer(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> None:
        msg = "the observability runtime is down"
        raise RuntimeError(msg)

    monkeypatch.setattr(observability, "get_runtime", fail)
    opener = Opener(_refused())
    error = _refused(WRONG_PASSWORD_MESSAGE)

    assert open_with_retry(opener) is opener.connection
    with pytest.raises(psycopg.OperationalError) as raised:
        open_with_retry(Opener(error))

    assert raised.value is error
    assert len(clock.waits) == 1


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        (CLIENT_LIMIT_MESSAGE, "client_limit_reached"),
        (f"{SERVER}FATAL:  Max client connections reached", "client_limit_reached"),
        (
            f"{SERVER}FATAL:  (EMAXCONN) max client connections reached, limit: 200",
            "client_limit_reached",
        ),
        (
            f'{SERVER}FATAL:  too many connections for role "reader"',
            "client_limit_reached",
        ),
        (f"{SERVER}FATAL:  sorry, too many clients already", "client_limit_reached"),
        (
            f"{SERVER}FATAL:  remaining connection slots are reserved for roles with "
            "the SUPERUSER attribute",
            "client_limit_reached",
        ),
        (WRONG_PASSWORD_MESSAGE, "credentials_refused"),
        (f"{SERVER}FATAL:  Tenant or user not found", "credentials_refused"),
        (
            f"{SERVER}FATAL:  (ENOTFOUND) tenant/user reader.private-project not found",
            "credentials_refused",
        ),
        (
            f"{SERVER}FATAL:  (EAUTHQUERY) user not found in the database",
            "credentials_refused",
        ),
        (
            f"{SERVER}FATAL:  (ECIRCUITBREAKER) too many authentication failures, new "
            "connections are temporarily blocked",
            "credentials_refused",
        ),
        (f'{SERVER}FATAL:  database "reports" does not exist', "credentials_refused"),
        (
            f'{SERVER}root certificate file "/home/reader/root.crt" does not exist',
            "tls_failed",
        ),
        (f'{SERVER}FATAL:  role "reader" does not exist', "credentials_refused"),
        (
            "failed to resolve host 'pooler.example.internal': [Errno 8] nodename nor "
            "servname provided, or not known",
            "host_not_found",
        ),
        (
            'could not translate host name "pooler.example.internal" to address: Name '
            "or service not known",
            "host_not_found",
        ),
        ("connection timeout expired", "timed_out"),
        (f"{SERVER}timeout expired", "timed_out"),
        (f"{SERVER}Operation timed out", "timed_out"),
        (
            "(ECHECKOUTTIMEOUT) unable to check out connection from the pool after "
            "60000ms in Transaction mode",
            "timed_out",
        ),
        (f"{SERVER}Connection refused", "refused_by_host"),
        (f"{SERVER}SSL error: certificate verify failed", "tls_failed"),
        (
            f"{SERVER}server does not support SSL, but SSL was required",
            "tls_failed",
        ),
        (f"{SERVER}SSL error: tlsv1 alert protocol version", "tls_failed"),
        (
            f"{SERVER}FATAL:  (ESSLREQUIRED) SSL connection is required",
            "tls_failed",
        ),
        (
            f'{SERVER}FATAL:  no pg_hba.conf entry for host "10.12.0.7", user '
            '"reader", database "postgres", SSL encryption',
            "credentials_refused",
        ),
        (
            f'{SERVER}FATAL:  pg_hba.conf rejects connection for host "10.12.0.7", '
            'user "reader", database "postgres", SSL encryption',
            "credentials_refused",
        ),
        (f"{SERVER}SSL connection has been closed unexpectedly", "unrecognised"),
        (f"{SERVER}SSL error: unexpected eof while reading", "unrecognised"),
        (f"{SERVER}SSL SYSCALL error: Connection reset by peer", "unrecognised"),
        (f"{SERVER}FATAL:  something new happened", "unrecognised"),
        ("", "unrecognised"),
    ],
)
def test_connection_failure_reason_comes_from_fixed_phrases(
    message: str, reason: str
) -> None:
    assert connection_failure_reason(_refused(message)) == reason


def test_every_reason_is_one_of_the_fixed_list() -> None:
    assert {reason.value for reason in ConnectionFailureReason} == {
        "client_limit_reached",
        "credentials_refused",
        "host_not_found",
        "timed_out",
        "refused_by_host",
        "tls_failed",
        "unrecognised",
    }

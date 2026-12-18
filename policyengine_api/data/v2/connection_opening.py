"""Opening a connection to API v2's database."""

from __future__ import annotations

import time  # noqa: F401  # the tests replace this module's clock
from enum import StrEnum
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["ConnectionFailureReason", "connection_failure_reason", "open_with_retry"]

ConnectionT = TypeVar("ConnectionT")


class ConnectionFailureReason(StrEnum):
    """Why a connection could not be opened."""

    UNRECOGNISED = "unrecognised"


def connection_failure_reason(_error: BaseException) -> ConnectionFailureReason:
    """Return why a connection could not be opened."""
    return ConnectionFailureReason.UNRECOGNISED


def open_with_retry(open_connection: Callable[[], ConnectionT]) -> ConnectionT:
    """Open a connection once."""
    return open_connection()

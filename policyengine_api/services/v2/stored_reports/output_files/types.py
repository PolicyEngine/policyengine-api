"""A simulation run's output file, and the failures of reading one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID


@dataclass(frozen=True)
class SimulationOutputFile:
    """Where a simulation run's output file is, and the SHA-256 of its contents.

    Both are None for a run with no file recorded.
    """

    simulation_run_id: UUID
    output_uri: str | None
    output_sha256: str | None


class SimulationOutputGoneError(LookupError):
    """The simulation run's output file no longer exists."""


class SimulationOutputStorageError(RuntimeError):
    """The output file could not be downloaded, though it may exist."""


class SimulationOutputUnreadableError(RuntimeError):
    """The output file's contents aren't what a report run's file holds."""


class SimulationOutputColumnMissingError(ValueError):
    """The output file lacks a column, as an older .py version's may."""

    def __init__(self, column: str) -> None:
        """Name the missing ``column``."""
        super().__init__(f"The run's simulation output has no column {column!r}")
        self.column = column

"""Database reads of where a report run's simulation output files are."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import col, select

from policyengine_api.data.v2.models import SimulationRun
from policyengine_api.services.v2.stored_reports.output_files.types import (
    SimulationOutputFile,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlmodel import Session


def read_output_files(
    session: Session, *, simulation_run_ids: Sequence[UUID]
) -> dict[UUID, SimulationOutputFile]:
    """Return each simulation run's output file by the run's ID, in one query."""
    statement = select(
        col(SimulationRun.id),
        col(SimulationRun.output_uri),
        col(SimulationRun.output_sha256),
    ).where(col(SimulationRun.id).in_(simulation_run_ids))
    return {
        simulation_run_id: SimulationOutputFile(
            simulation_run_id=simulation_run_id,
            output_uri=output_uri,
            output_sha256=output_sha256,
        )
        for simulation_run_id, output_uri, output_sha256 in session.exec(statement)
    }

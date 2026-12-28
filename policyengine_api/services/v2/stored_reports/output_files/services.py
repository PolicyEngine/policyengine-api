"""Read columns of the output files the simulation service's workers write."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from policyengine_api.services.v2.stored_reports.output_files.types import (
        SimulationOutputFile,
    )


def download_output_file(output_uri: str) -> bytes:
    """Return the contents of the output file at ``output_uri``."""
    raise NotImplementedError


def read_simulation_output(
    output_file: SimulationOutputFile,
    *,
    entity: str,
    columns: Sequence[str],
    download: Callable[[str], bytes],
) -> dict[str, list[Any]]:
    """Return ``columns`` of the entity's table in the output file, as stored."""
    raise NotImplementedError

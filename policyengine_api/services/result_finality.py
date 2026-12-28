"""When an API v1 simulation's or report's stored result no longer changes."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from policyengine_api.data.v1_models import ReportOutput, Simulation


def has_final_result(record: Simulation | ReportOutput) -> bool:
    """Return whether the record is complete, has its output and has no active run.

    An empty output, such as ``{}``, is no result. A run started on a complete
    record is active until its own result is stored, so that result is still
    taken.
    """
    return (
        record.status == "complete"
        and bool(record.output)
        and record.active_run_id is None
    )

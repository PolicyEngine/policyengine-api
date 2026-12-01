"""Detect changes to stored v1 results.

Simulation and report records are shared. Once a service has verified that a
complete result is final, a PATCH can only repeat the stored state, as when a
browser retries a completed save.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from sqlalchemy.orm.attributes import flag_modified

from policyengine_api.runtime_cache.result_verification import (
    bind_stored_output,
    result_digest,
    verified_result,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from policyengine_api.data.v1_models import (
        ReportOutput,
        ReportOutputRun,
        Simulation,
        SimulationRun,
    )


def changes_stored_result(
    record: "Simulation | ReportOutput", values: Mapping[str, object]
) -> bool:
    """Whether applying ``values`` would change any of those fields on ``record``.

    ``values`` holds decoded JSON, as stored, so a retry in either encoding of the
    same output is a repeat.
    """
    for field, value in values.items():
        stored = getattr(record, field)
        if field == "output":
            proposed = result_digest(value)
            if proposed is not None and proposed == result_digest(stored):
                continue
            evidence = verified_result(stored, record.output_verification)
            if (
                proposed is None
                or evidence is None
                or proposed != evidence.get("calculation_digest")
            ):
                return True
        elif stored != value:
            return True
    return False


def apply_result_values(
    record: "Simulation | ReportOutput | SimulationRun | ReportOutputRun",
    values: Mapping[str, object],
) -> None:
    """Persist supplied JSON even if Python equates its numbers and booleans."""
    for field, value in values.items():
        setattr(record, field, value)
    if "output" in values:
        flag_modified(record, "output")


def store_output_verification(
    session: "Session",
    record: "Simulation | ReportOutput",
    evidence: dict[str, str] | None,
) -> None:
    """Persist evidence bound to the MySQL representation of the accepted result."""
    if evidence is not None:
        session.flush()
        session.refresh(record, attribute_names=["output"])
        evidence = bind_stored_output(record.output, evidence)
    record.output_verification = evidence

"""A complete report keeps its result when two requests store one at once, on MySQL.

Use the local, Alembic-migrated MySQL database that ``ALEMBIC_DATABASE_URL``
names. Only the rows the test creates are removed during cleanup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, or_, select

from policyengine_api.data.v1_models import (
    ReportOutput,
    ReportOutputRun,
    Simulation,
    SimulationRun,
)
from policyengine_api.services.report_output_service import ReportOutputService
from policyengine_api.services.simulation_service import SimulationService
from tests.fixtures.services.report_output_fixtures import insert_outdated_report_output

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def simulation_id(v1_sessions: sessionmaker[Session]) -> Iterator[int]:
    """Yield a simulation of its own; it goes afterwards with its reports."""
    stored_id = (
        SimulationService(v1_sessions)
        .get_or_create_simulation("uk", f"household-{uuid4().hex}", "household", 1)
        .simulation.id
    )
    yield stored_id
    with v1_sessions.begin() as session:
        report_ids = session.scalars(
            select(ReportOutput.id).where(
                or_(
                    ReportOutput.simulation_1_id == stored_id,
                    ReportOutput.simulation_2_id == stored_id,
                )
            )
        ).all()
        for model, column, ids in (
            (ReportOutputRun, ReportOutputRun.report_output_id, report_ids),
            (ReportOutput, ReportOutput.id, report_ids),
            (SimulationRun, SimulationRun.simulation_id, [stored_id]),
            (Simulation, Simulation.id, [stored_id]),
        ):
            session.execute(delete(model).where(column.in_(ids)))


def test_an_update_by_outdated_id_keeps_a_result_another_request_stored(
    v1_sessions: sessionmaker[Session],
    simulation_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other request commits after this one has found the current report."""
    outdated_id = insert_outdated_report_output(
        v1_sessions,
        monkeypatch,
        country_id="uk",
        simulation_1_id=simulation_id,
        simulation_2_id=None,
        year="2027",
        output={"outdated": True},
    )
    service = ReportOutputService(v1_sessions)
    current_id = service.resolve_report_output("uk", outdated_id).report_output.id
    find = service._find_existing_report_output

    def find_then_complete(session: Session, *arguments: Any) -> ReportOutput | None:
        found = find(session, *arguments)
        first = ReportOutputService(v1_sessions).update_report_output(
            "uk", current_id, status="complete", output={"first": True}
        )
        assert first is not None
        assert first.changed
        return found

    monkeypatch.setattr(service, "_find_existing_report_output", find_then_complete)
    later = service.update_report_output(
        "uk", outdated_id, status="complete", output={"later": True}
    )

    assert later is not None
    assert not later.changed
    with v1_sessions() as session:
        stored = session.get_one(ReportOutput, current_id)
        runs = session.scalars(
            select(ReportOutputRun).where(
                ReportOutputRun.report_output_id == current_id
            )
        ).all()
        assert stored.output == {"first": True}
        assert [run.output for run in runs] == [{"first": True}]

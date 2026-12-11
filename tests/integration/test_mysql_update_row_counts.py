"""Real MySQL checks of v1 ORM update row counts and report completion locks.

SQLAlchemy raises StaleDataError when an ORM UPDATE reports fewer rows than it
expected. MySQL counts only the rows whose values changed unless the connection
sets the CLIENT.FOUND_ROWS flag, so an UPDATE that writes values the row already
holds reports 0 rows without it.

Use the local, Alembic-migrated MySQL database that ``ALEMBIC_DATABASE_URL``
names. API v1's own engine is built as in production, with a stand-in for the
Cloud SQL connector that opens pymysql connections to that server and passes on
the connection arguments the engine gives it, as the real connector does
(``v1_cloud_sql_sessions``). Each test cleans up its own rows.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event, local
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

import pytest
from flask import Flask
from sqlalchemy import delete, inspect, select, update
from sqlalchemy.orm.exc import StaleDataError

from policyengine_api.constants import get_report_output_cache_version
from policyengine_api.data import orm
from policyengine_api.data.v1_models import (
    ReportOutput,
    ReportOutputRun,
    Simulation,
    SimulationRun,
)
from policyengine_api.routes.error_routes import error_bp
from policyengine_api.routes.report_output_routes import report_output_bp
from policyengine_api.runtime_cache.core import CacheNamespace
from policyengine_api.runtime_cache.fake import InMemoryCacheBackend
from policyengine_api.runtime_cache.result_verification import (
    CalculationRuntime,
    HouseholdResultKey,
    HouseholdResultVerificationCache,
)
from policyengine_api.services.report_output_service import (
    ReportOutputAlreadyCompleteError,
    ReportOutputService,
)
from policyengine_api.services.simulation_service import (
    SimulationAlreadyCompleteError,
    SimulationService,
)
from tests.fixtures.database_sessions import (
    observe_v1_session_activity,
    v1_cloud_sql_sessions,
)
from tests.fixtures.result_verification import result_evidence

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import CursorResult
    from sqlalchemy.orm import Session, sessionmaker
    from sqlalchemy.sql.dml import Update


@pytest.fixture
def v1_engine_sessions(
    monkeypatch: pytest.MonkeyPatch, disposable_v1_database_url: str
) -> Iterator[sessionmaker[Session]]:
    """Yield API v1's Session factory, on the engine orm._build_remote_engine builds."""
    with v1_cloud_sql_sessions(monkeypatch, disposable_v1_database_url) as sessions:
        yield sessions


@pytest.fixture
def sessions_without_found_rows(
    monkeypatch: pytest.MonkeyPatch, disposable_v1_database_url: str
) -> Iterator[sessionmaker[Session]]:
    """Yield Session factories on the v1 engine, its connections with no client flags.

    Only the CLIENT.FOUND_ROWS flag the engine passes to each connection
    differs from API v1's engine: it is replaced by none.
    """
    monkeypatch.setattr(orm, "MYSQL_CLIENT_FOUND_ROWS_FLAG", 0)
    with v1_cloud_sql_sessions(monkeypatch, disposable_v1_database_url) as sessions:
        yield sessions


def _create_pending_report_output(sessions: sessionmaker[Session]) -> int:
    with sessions.begin() as session:
        report_output = ReportOutput(
            country_id="us",
            simulation_1_id=0,
            api_version="found-rows",
            status="pending",
        )
        session.add(report_output)
        session.flush()
        return report_output.id


def _delete_report_output(
    sessions: sessionmaker[Session], report_output_id: int
) -> None:
    with sessions.begin() as session:
        session.execute(delete(ReportOutput).where(ReportOutput.id == report_output_id))


def _set_complete(report_output_id: int) -> Update:
    """Return an ORM UPDATE that sets the row complete behind any loaded object."""
    return (
        update(ReportOutput)
        .where(ReportOutput.id == report_output_id)
        .values(status="complete")
        .execution_options(synchronize_session=False)
    )


def _row_count(session: Session, statement: Update) -> int:
    """Run an UPDATE in the Session and return the row count MySQL reports."""
    result = cast("CursorResult[Any]", session.execute(statement))
    return result.rowcount


def _rows_reported_for_unchanged_update(
    sessions: sessionmaker[Session], report_output_id: int
) -> int:
    """Return the row count of an ORM UPDATE that writes the values the row holds.

    The first UPDATE sets the pending row complete and the second sets it
    complete again. Closing the Session rolls both back.
    """
    with sessions() as session:
        assert _row_count(session, _set_complete(report_output_id)) == 1
        return _row_count(session, _set_complete(report_output_id))


def _complete_report_output_already_completed_by_statement(
    sessions: sessionmaker[Session], report_output_id: int
) -> None:
    """Have the ORM write a status that an UPDATE set earlier in the same transaction.

    The ORM loads the row while it is pending, an ORM UPDATE statement then sets
    it complete without changing the loaded object, and the object sets complete
    again and flushes. MySQL finds the row but changes nothing.
    """
    with sessions.begin() as session:
        report_output = session.scalar(
            select(ReportOutput)
            .where(ReportOutput.id == report_output_id)
            .with_for_update()
        )
        assert report_output is not None
        assert report_output.status == "pending"
        session.execute(_set_complete(report_output_id))
        report_output.status = "complete"
        session.flush()


def test_orm_update_to_unchanged_values_raises_without_found_rows(
    sessions_without_found_rows: sessionmaker[Session],
) -> None:
    report_output_id = _create_pending_report_output(sessions_without_found_rows)
    try:
        assert (
            _rows_reported_for_unchanged_update(
                sessions_without_found_rows, report_output_id
            )
            == 0
        )
        with pytest.raises(StaleDataError, match="0 were matched"):
            _complete_report_output_already_completed_by_statement(
                sessions_without_found_rows, report_output_id
            )
    finally:
        _delete_report_output(sessions_without_found_rows, report_output_id)


def test_v1_engine_orm_update_to_unchanged_values_succeeds(
    v1_engine_sessions: sessionmaker[Session],
) -> None:
    report_output_id = _create_pending_report_output(v1_engine_sessions)
    try:
        assert (
            _rows_reported_for_unchanged_update(v1_engine_sessions, report_output_id)
            == 1
        )
        _complete_report_output_already_completed_by_statement(
            v1_engine_sessions, report_output_id
        )

        with v1_engine_sessions() as session:
            report_output = session.get(ReportOutput, report_output_id)
            assert report_output is not None
            assert report_output.status == "complete"
    finally:
        _delete_report_output(v1_engine_sessions, report_output_id)


@pytest.fixture
def competing_report_ids(v1_sessions, request):
    """Create an outdated report and either a pending equivalent or a second alias."""
    with v1_sessions.begin() as session:
        output = {"result": {"people": {}}, "policyengine_bundle": None}
        simulation = Simulation(
            country_id="us",
            api_version=result_evidence(output)["model_version"],
            status="complete",
            output=output,
            output_verification=result_evidence(output),
            population_id=str(uuid4().int),
            population_type="household",
            policy_id=1,
        )
        session.add(simulation)
        session.flush()
        simulation_id = simulation.id
        outdated = ReportOutput(
            country_id="us",
            simulation_1_id=simulation_id,
            api_version="older",
            year="2025",
        )
        session.add(outdated)
        session.flush()
        outdated_id = outdated.id
    try:
        if getattr(request, "param", None) == "two-outdated":
            with v1_sessions.begin() as session:
                other = ReportOutput(
                    country_id="us",
                    simulation_1_id=simulation_id,
                    api_version="oldest",
                    year="2025",
                )
                session.add(other)
                session.flush()
                second_id = other.id
        else:
            view = ReportOutputService(v1_sessions).resolve_report_output(
                "us", outdated_id
            )
            second_id = view.report_output.id
        yield outdated_id, second_id, {str(simulation_id): output}
    finally:
        with v1_sessions.begin() as session:
            report_ids = select(ReportOutput.id).where(
                ReportOutput.simulation_1_id == simulation_id
            )
            session.execute(
                delete(ReportOutputRun).where(
                    ReportOutputRun.report_output_id.in_(report_ids)
                )
            )
            session.execute(
                delete(ReportOutput).where(
                    ReportOutput.simulation_1_id == simulation_id
                )
            )
            session.execute(
                delete(SimulationRun).where(
                    SimulationRun.simulation_id == simulation_id
                )
            )
            session.execute(delete(Simulation).where(Simulation.id == simulation_id))


def _report_snapshot(session, report_id):
    report = session.get(ReportOutput, report_id)
    runs = session.scalars(
        select(ReportOutputRun)
        .where(ReportOutputRun.report_output_id == report_id)
        .order_by(ReportOutputRun.run_sequence)
    )
    return (
        {
            attr.key: getattr(report, attr.key)
            for attr in inspect(ReportOutput).column_attrs
        },
        [
            {
                attr.key: getattr(run, attr.key)
                for attr in inspect(ReportOutputRun).column_attrs
            }
            for run in runs
        ],
    )


def test_overlapping_v1_report_completions_keep_the_winning_result_and_runs(
    v1_sessions, competing_report_ids, monkeypatch
):
    outdated_id, current_id, verified_output = competing_report_ids
    app = Flask(__name__)
    app.register_blueprint(error_bp)
    app.register_blueprint(report_output_bp)
    monkeypatch.setattr(
        "policyengine_api.routes.report_output_routes.report_output_service",
        ReportOutputService(v1_sessions),
    )
    with v1_sessions() as session:
        outdated_before = _report_snapshot(session, outdated_id)

    winner_waiting = Event()
    alias_lock_attempted = Event()
    release_winner = Event()
    role = local()
    winner_snapshot = []
    timeout = 10

    def pause_winning_commit(session):
        if getattr(role, "name", None) == "current":
            winner_snapshot.append(_report_snapshot(session, current_id))
            winner_waiting.set()
            assert release_winner.wait(timeout), "the winning commit was not released"

    def observe_alias_lock(_conn, _cursor, statement, parameters, _context, _many):
        if (
            getattr(role, "name", None) == "outdated"
            and "FOR UPDATE" in statement
            and "FROM report_outputs" in statement
            and current_id in parameters.values()
        ):
            alias_lock_attempted.set()

    def complete(name, report_id, output):
        role.name = name
        return app.test_client().patch(
            "/us/report",
            json={
                "id": report_id,
                "status": "complete",
                "output": output,
            },
        )

    with (
        observe_v1_session_activity(
            v1_sessions, pause_winning_commit, observe_alias_lock
        ),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        winning = executor.submit(complete, "current", current_id, verified_output)
        try:
            assert winner_waiting.wait(timeout), (
                "the first update did not stage a completion"
            )
            losing = executor.submit(
                complete, "outdated", outdated_id, {"household": "second"}
            )
            # The alias has read the pending row while the first write is
            # uncommitted and has reached the locking read of the same row.
            assert alias_lock_attempted.wait(timeout), (
                "the alias did not lock the current report"
            )
        finally:
            release_winner.set()

        assert winning.result(timeout).status_code == 200
        assert losing.result(timeout).status_code == 409

    with v1_sessions() as session:
        report, runs = _report_snapshot(session, current_id)
        assert (report, runs) == winner_snapshot[0]
        assert (report["output"], report["output_verification"]) == (
            verified_output,
            result_evidence(verified_output),
        )
        assert len(runs) == 1
        assert runs[0]["status"] == "complete"
        assert runs[0]["output"] == report["output"]
        assert _report_snapshot(session, outdated_id) == outdated_before


@pytest.mark.parametrize("competing_report_ids", ["two-outdated"], indirect=True)
@pytest.mark.parametrize("outcome", ["conflict", "retry", "correctable"])
def test_two_outdated_report_completions_cannot_create_competing_current_reports(
    v1_sessions, competing_report_ids, monkeypatch, outcome
):
    first_id, second_id, verified_output = competing_report_ids
    winner_verified = outcome != "correctable"
    first_output = verified_output if winner_verified else {"provisional": True}
    second_output = verified_output if outcome == "retry" else {"replacement": True}
    simulation_id = int(next(iter(verified_output)))
    app = Flask(__name__)
    app.register_blueprint(error_bp)
    app.register_blueprint(report_output_bp)
    monkeypatch.setattr(
        "policyengine_api.routes.report_output_routes.report_output_service",
        ReportOutputService(v1_sessions),
    )
    winner_staged = Event()
    loser_attempted_insert = Event()
    release_winner = Event()
    role = local()
    timeout = 10

    def pause_winner(session):
        if (
            getattr(role, "name", None) == "winner"
            and not session.in_nested_transaction()
        ):
            winner_staged.set()
            assert release_winner.wait(timeout), "the first completion was not released"

    def observe_insert(_conn, _cursor, statement, _params, _context, _many):
        if (
            getattr(role, "name", None) == "loser"
            and "INSERT INTO report_outputs " in statement
        ):
            loser_attempted_insert.set()

    def complete(name, report_id, output):
        role.name = name
        return app.test_client().patch(
            "/us/report", json={"id": report_id, "status": "complete", "output": output}
        )

    with (
        observe_v1_session_activity(v1_sessions, pause_winner, observe_insert),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        winner = executor.submit(complete, "winner", first_id, first_output)
        try:
            assert winner_staged.wait(timeout), "the first completion did not stage"
            loser = executor.submit(complete, "loser", second_id, second_output)
            assert loser_attempted_insert.wait(timeout), (
                "the second insert did not overlap"
            )
        finally:
            release_winner.set()
        assert winner.result(timeout).status_code == 200
        response = loser.result(timeout)
        assert response.status_code == (409 if outcome == "conflict" else 200)
        if response.status_code == 200:
            result = response.get_json()["result"]
            assert result["id"] == second_id
            assert result["started_at"]
            assert result["finished_at"]

    _assert_current_report_and_runs(
        v1_sessions,
        simulation_id,
        first_output if winner_verified else second_output,
        result_evidence(verified_output) if winner_verified else None,
        verified_output[str(simulation_id)],
    )


def _assert_current_report_and_runs(
    sessions, simulation_id, expected_output, expected_evidence, simulation_output
):
    with sessions() as session:
        current = session.scalars(
            select(ReportOutput).where(
                ReportOutput.simulation_1_id == simulation_id,
                ReportOutput.api_version == get_report_output_cache_version("us"),
            )
        ).one()
        assert current.output == expected_output
        assert current.output_verification == expected_evidence
        report_run = session.scalars(
            select(ReportOutputRun).where(
                ReportOutputRun.report_output_id == current.id
            )
        ).one()
        simulation_run = session.scalars(
            select(SimulationRun).where(SimulationRun.simulation_id == simulation_id)
        ).one()
        assert current.latest_successful_run_id == report_run.id
        assert report_run.output == expected_output
        assert simulation_run.output == simulation_output


def test_mysql_json_round_trip_preserves_verified_output_and_retries(
    v1_sessions, competing_report_ids
):
    _, report_id, linked = competing_report_ids
    simulation_id = int(next(iter(linked)))
    with v1_sessions.begin() as session:
        simulation = session.get(Simulation, simulation_id)
        simulation.status = "pending"
        simulation.output = None
        simulation.output_verification = None
        key = HouseholdResultKey("us", simulation.population_id, simulation.policy_id)

    verification = HouseholdResultVerificationCache(
        InMemoryCacheBackend(), CacheNamespace("test", "mysql-round-trip")
    )
    calculated = {
        "result": {"example": 0.040940000000000004},
        "policyengine_bundle": None,
    }
    verification.record(key, calculated, CalculationRuntime.installed("us"))
    simulations = SimulationService(v1_sessions, verification)
    reports = ReportOutputService(v1_sessions)
    saved = simulations.update_simulation(
        "us", simulation_id, status="complete", output=calculated
    )
    assert saved.output == {"result": {"example": 0.04094}, "policyengine_bundle": None}
    assert saved.output != calculated

    reports.update_report_output(
        "us", report_id, status="complete", output={str(simulation_id): calculated}
    )
    for output in (calculated, saved.output):
        repeated = simulations.update_simulation(
            "us", simulation_id, status="complete", output=output
        )
        assert repeated.output == saved.output
        repeated_report = reports.update_report_output(
            "us", report_id, status="complete", output={str(simulation_id): output}
        )
        assert repeated_report.report_output.output == {
            str(simulation_id): saved.output
        }
    with pytest.raises(SimulationAlreadyCompleteError):
        simulations.update_simulation("us", simulation_id, output={"wrong": True})
    with pytest.raises(ReportOutputAlreadyCompleteError):
        reports.update_report_output("us", report_id, output={"wrong": True})

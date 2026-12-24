"""Simulation and report answers leave out household results and their error text."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from flask import Flask
from sqlalchemy import event

from policyengine_api.data.v1_models import ReportOutput, ReportOutputRun, Simulation
from policyengine_api.routes.report_output_routes import (
    report_output_bp,
    report_output_service,
)
from policyengine_api.routes.simulation_routes import simulation_bp
from policyengine_api.services.simulation_service import SimulationService
from tests.fixtures.services.report_output_fixtures import (
    FinishedImpacts,
    insert_outdated_report_output,
)

if TYPE_CHECKING:
    from flask.testing import FlaskClient
    from sqlalchemy.orm import ORMExecuteState, Session, sessionmaker
    from werkzeug.test import TestResponse

RESULT = {"household_net_income": {"2026": 12345}}
YEAR = "2026"


class Population(NamedTuple):
    """A simulation's population, and the output its answers return for RESULT."""

    country_id: str
    population_type: str
    population_id: str
    returned_output: str | None


HOUSEHOLD = Population("us", "household", "42", None)
OTHER_HOUSEHOLD = Population("us", "household", "43", None)
# A completed US economy report also needs SPM provenance; a UK one doesn't.
GEOGRAPHY = Population("uk", "geography", "uk", json.dumps(RESULT))
US = Population("us", "geography", "us", json.dumps(RESULT))
CALIFORNIA = Population("us", "geography", "state/ca", json.dumps(RESULT))

population = pytest.mark.parametrize(
    "simulated", [HOUSEHOLD, GEOGRAPHY], ids=["household", "geography"]
)
simulation_count = pytest.mark.parametrize("count", [1, 2])


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> FlaskClient:
    monkeypatch.setattr(
        report_output_service, "_finished_impacts", FinishedImpacts(RESULT)
    )
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(simulation_bp)
    app.register_blueprint(report_output_bp)
    return app.test_client()


def _simulate(
    sessions: sessionmaker[Session], simulated: Population, policy_id: int = 1
) -> int:
    """Store a pending simulation and return its ID."""
    creation = SimulationService(sessions).get_or_create_simulation(
        simulated.country_id,
        simulated.population_id,
        simulated.population_type,
        policy_id,
    )
    return creation.simulation.id


def _report_payload(
    sessions: sessionmaker[Session], simulated: Population, count: int
) -> dict[str, Any]:
    """Store ``count`` simulations and return the body that reports on them."""
    simulation_ids = [
        _simulate(sessions, simulated, policy_id) for policy_id in range(1, count + 1)
    ]
    return {
        "simulation_1_id": simulation_ids[0],
        "simulation_2_id": simulation_ids[1] if count > 1 else None,
        "year": YEAR,
    }


def _result(response: TestResponse, status_code: int = 200) -> dict[str, Any]:
    body: Any = response.get_json()
    assert response.status_code == status_code, body
    result: dict[str, Any] = body["result"]
    return result


@population
def test_simulation_answers(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
) -> None:
    identity = {
        "population_id": simulated.population_id,
        "population_type": simulated.population_type,
        "policy_id": 1,
    }
    path = f"/{simulated.country_id}/simulation"
    created = _result(client.post(path, json=identity), 201)
    assert created["output"] is None
    simulation_id = created["id"]

    answers = [
        client.patch(
            path, json={"id": simulation_id, "status": "complete", "output": RESULT}
        ),
        client.get(f"{path}/{simulation_id}"),
        client.post(path, json=identity),
    ]

    for answer in answers:
        result = _result(answer)
        assert result["output"] == simulated.returned_output
        assert result["id"] == simulation_id
        assert result["status"] == "complete"
        assert result["error_message"] is None
        assert {field: result[field] for field in identity} == identity
        assert json.loads(result["simulation_spec_json"]) == {
            "country_id": simulated.country_id,
            **identity,
        }
        assert result["latest_successful_run_id"] is not None
    with orm_session_factory() as session:
        stored = session.get_one(Simulation, simulation_id)
        assert stored.output == RESULT


FAILURE = {"status": "error", "output": RESULT, "error_message": "It failed"}


def _returned_error(simulated: Population) -> str | None:
    return None if simulated.population_type == "household" else "It failed"


@population
def test_failed_simulation_answers(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
) -> None:
    path = f"/{simulated.country_id}/simulation"
    simulation_id = _simulate(orm_session_factory, simulated)

    for answer in (
        client.patch(path, json={"id": simulation_id, **FAILURE}),
        client.get(f"{path}/{simulation_id}"),
    ):
        result = _result(answer)
        assert result["status"] == "error"
        assert result["error_message"] == _returned_error(simulated)
        assert result["output"] == simulated.returned_output
    with orm_session_factory() as session:
        stored = session.get_one(Simulation, simulation_id)
        assert stored.error_message == "It failed"


@population
@simulation_count
def test_failed_report_answers(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
    count: int,
) -> None:
    path = f"/{simulated.country_id}/report"
    payload = _report_payload(orm_session_factory, simulated, count)
    report_id = _result(client.post(path, json=payload), 201)["id"]

    for answer in (
        client.patch(path, json={"id": report_id, **FAILURE}),
        client.get(f"{path}/{report_id}"),
    ):
        result = _result(answer)
        assert result["status"] == "error"
        assert result["error_message"] == _returned_error(simulated)
        # A household report's is stored and left out; an economy one's is not stored.
        assert result["output"] is None
    with orm_session_factory() as session:
        stored = session.get_one(ReportOutput, report_id)
        assert stored.error_message == "It failed"
        is_household = simulated.population_type == "household"
        assert stored.output == (RESULT if is_household else None)


@population
@simulation_count
def test_report_answers(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
    count: int,
) -> None:
    path = f"/{simulated.country_id}/report"
    payload = _report_payload(orm_session_factory, simulated, count)
    created = _result(client.post(path, json=payload), 201)
    assert created["output"] is None
    report_id = created["id"]
    kind = {
        ("household", 1): "household_single",
        ("household", 2): "household_comparison",
        ("geography", 1): "economy_single",
        ("geography", 2): "economy_comparison",
    }[simulated.population_type, count]

    answers = [
        client.patch(
            path, json={"id": report_id, "status": "complete", "output": RESULT}
        ),
        client.get(f"{path}/{report_id}"),
        client.post(path, json=payload),
    ]

    for answer in answers:
        result = _result(answer)
        assert result["output"] == simulated.returned_output
        assert result["id"] == report_id
        assert result["status"] == "complete"
        assert result["error_message"] is None
        assert {field: result[field] for field in payload} == payload
        assert result["report_kind"] == kind
        assert result["report_spec_json"]["report_kind"] == kind
        assert result["finished_at"] is not None
    with orm_session_factory() as session:
        stored = session.get_one(ReportOutput, report_id)
        assert stored.output == RESULT
        run = session.get_one(ReportOutputRun, stored.latest_successful_run_id)
        assert run.output == RESULT


@population
@simulation_count
def test_report_answers_under_an_outdated_id(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    simulated: Population,
    count: int,
) -> None:
    path = f"/{simulated.country_id}/report"
    payload = _report_payload(orm_session_factory, simulated, count)
    outdated_id = insert_outdated_report_output(
        orm_session_factory,
        monkeypatch,
        country_id=simulated.country_id,
        output=RESULT,
        **payload,
    )

    for answer in (
        client.patch(
            path, json={"id": outdated_id, "status": "complete", "output": RESULT}
        ),
        client.get(f"{path}/{outdated_id}"),
    ):
        result = _result(answer)
        assert result["id"] == outdated_id
        assert result["status"] == "complete"
        assert result["output"] == simulated.returned_output


@pytest.mark.parametrize(
    "populations",
    [(HOUSEHOLD, OTHER_HOUSEHOLD), (US, HOUSEHOLD), (HOUSEHOLD, US)],
    ids=["households", "household-second", "household-first"],
)
def test_reports_without_a_kind_are_told_apart_by_their_simulations(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    populations: tuple[Population, Population],
) -> None:
    first_id, second_id = (
        _simulate(orm_session_factory, simulated) for simulated in populations
    )
    payload = {"simulation_1_id": first_id, "simulation_2_id": second_id, "year": YEAR}
    report_id = _result(client.post("/us/report", json=payload), 201)["id"]

    for answer in (
        client.patch(
            "/us/report", json={"id": report_id, "status": "complete", "output": RESULT}
        ),
        client.get(f"/us/report/{report_id}"),
        client.post("/us/report", json=payload),
    ):
        result = _result(answer)
        assert result["report_kind"] is None
        assert result["status"] == "complete"
        assert result["output"] is None


def test_a_stored_report_without_a_kind_on_two_places_returns_its_output(
    client: FlaskClient, orm_session_factory: sessionmaker[Session]
) -> None:
    first_id, second_id = (
        _simulate(orm_session_factory, simulated) for simulated in (US, CALIFORNIA)
    )
    payload = {"simulation_1_id": first_id, "simulation_2_id": second_id, "year": YEAR}
    report_id = _result(client.post("/us/report", json=payload), 201)["id"]
    with orm_session_factory.begin() as session:
        stored = session.get_one(ReportOutput, report_id)
        stored.status, stored.output = "complete", RESULT

    result = _result(client.get(f"/us/report/{report_id}"))

    assert result["report_kind"] is None
    assert result["output"] == json.dumps(RESULT)


def test_report_whose_simulation_is_missing_returns_no_output(
    client: FlaskClient, orm_session_factory: sessionmaker[Session]
) -> None:
    simulation_id = _simulate(orm_session_factory, HOUSEHOLD)
    report = {"simulation_1_id": simulation_id, "year": YEAR}
    report_id = _result(client.post("/us/report", json=report), 201)["id"]
    with orm_session_factory.begin() as session:
        stored = session.get_one(ReportOutput, report_id)
        stored.simulation_1_id = simulation_id + 1000
        stored.report_kind = None
        stored.status = "complete"
        stored.output = RESULT

    result = _result(client.get(f"/us/report/{report_id}"))

    assert result["status"] == "complete"
    assert result["output"] is None


@pytest.mark.parametrize(
    ("populations", "stale_kind", "returned_output"),
    [
        ((US, HOUSEHOLD), "economy_comparison", None),
        ((HOUSEHOLD, OTHER_HOUSEHOLD), "economy_comparison", None),
        ((US, CALIFORNIA), "household_comparison", json.dumps(RESULT)),
    ],
    ids=["household-second", "households", "geographies"],
)
def test_a_report_with_an_outdated_kind_is_told_apart_by_its_simulations(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    populations: tuple[Population, Population],
    stale_kind: str,
    returned_output: str | None,
) -> None:
    first_id, second_id = (
        _simulate(orm_session_factory, simulated) for simulated in populations
    )
    payload = {"simulation_1_id": first_id, "simulation_2_id": second_id, "year": YEAR}
    report_id = _result(client.post("/us/report", json=payload), 201)["id"]
    with orm_session_factory.begin() as session:
        stored = session.get_one(ReportOutput, report_id)
        stored.report_kind = stale_kind
        stored.status = "complete"
        stored.output = RESULT

    result = _result(client.get(f"/us/report/{report_id}"))

    assert result["report_kind"] == stale_kind
    assert result["output"] == returned_output


@pytest.mark.parametrize(
    ("simulated", "stale_kind", "returned_output"),
    [
        (HOUSEHOLD, "economy_comparison", None),
        (US, "economy_comparison", json.dumps(RESULT)),
        (US, "household_comparison", None),
    ],
    ids=["household", "economy-report", "household-report"],
)
def test_a_report_missing_its_second_simulation(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
    stale_kind: str,
    returned_output: str | None,
) -> None:
    simulation_id = _simulate(orm_session_factory, simulated)
    payload = {"simulation_1_id": simulation_id, "year": YEAR}
    report_id = _result(client.post("/us/report", json=payload), 201)["id"]
    with orm_session_factory.begin() as session:
        stored = session.get_one(ReportOutput, report_id)
        stored.simulation_2_id = simulation_id + 1000
        stored.report_kind = stale_kind
        stored.status = "complete"
        stored.output = RESULT

    result = _result(client.get(f"/us/report/{report_id}"))

    assert result["output"] == returned_output


@pytest.mark.parametrize(
    ("population_type", "returned_output"),
    [
        ("Household", None),
        (" household ", None),
        ("", None),
        ("Geography", json.dumps(RESULT)),
        ("geography ", json.dumps(RESULT)),
    ],
)
def test_older_spellings_of_a_population_type(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    population_type: str,
    returned_output: str | None,
) -> None:
    simulation_id = _simulate(orm_session_factory, GEOGRAPHY)
    report = {"simulation_1_id": simulation_id, "year": YEAR}
    report_id = _result(client.post("/uk/report", json=report), 201)["id"]
    with orm_session_factory.begin() as session:
        for stored in (
            session.get_one(Simulation, simulation_id),
            session.get_one(ReportOutput, report_id),
        ):
            stored.status = "complete"
            stored.output = RESULT
        session.get_one(Simulation, simulation_id).population_type = population_type

    simulation = _result(client.get(f"/uk/simulation/{simulation_id}"))
    report = _result(client.get(f"/uk/report/{report_id}"))

    assert simulation["output"] == returned_output
    assert report["output"] == returned_output


@population
@simulation_count
def test_reading_a_report_reads_its_simulations_once_more(
    client: FlaskClient,
    orm_session_factory: sessionmaker[Session],
    simulated: Population,
    count: int,
) -> None:
    path = f"/{simulated.country_id}/report"
    payload = _report_payload(orm_session_factory, simulated, count)
    report_id = _result(client.post(path, json=payload), 201)["id"]
    client.patch(path, json={"id": report_id, "status": "complete", "output": RESULT})
    simulation_reads: list[ORMExecuteState] = []

    def record(statement: ORMExecuteState) -> None:
        if statement.bind_mapper is Simulation.__mapper__:
            simulation_reads.append(statement)

    event.listen(orm_session_factory, "do_orm_execute", record)
    try:
        result = _result(client.get(f"{path}/{report_id}"))
    finally:
        event.remove(orm_session_factory, "do_orm_execute", record)

    assert result["output"] == simulated.returned_output
    assert len(simulation_reads) == count + 1

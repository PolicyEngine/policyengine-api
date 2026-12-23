"""Submit household calculations through the route and the database-backed services.

The countries, households, policies and dynamics services read a SQLite
database with the v2 tables, so the policy and dynamic checks run the real
catalog query; only the simulation service is a stand-in.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from flask import Flask
from sqlalchemy import func, select

from policyengine_api.asgi_factory import create_asgi_app
from policyengine_api.data.v2.models import (
    Country,
    Dynamic,
    DynamicParameter,
    DynamicParameterValue,
    Household,
    Parameter,
    ParameterValue,
    Policy,
    TaxBenefitModel,
    TaxBenefitModelVersion,
    UserHouseholdAssociation,
)
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.libs.simulation_household_calculations import (
    SimulationHouseholdCalculationClient,
)
from policyengine_api.migration_flags import (
    RouteImplementation,
    RouteImplementationSettings,
)
from policyengine_api.observability.identifiers import OBSERVABILITY_ID_HEADER
from policyengine_api.request_context import REQUEST_ID_HEADER
from policyengine_api.services.v2.countries.database_session import (
    CountryDatabaseSession,
)
from policyengine_api.services.v2.countries.services import V2CountryService
from policyengine_api.services.v2.dynamics.database_session import (
    DynamicDatabaseSession,
)
from policyengine_api.services.v2.dynamics.services import V2DynamicService
from policyengine_api.services.v2.household_calculations.database_session import (
    HouseholdCalculationDatabaseSession,
)
from policyengine_api.services.v2.household_calculations.services import (
    V2HouseholdCalculationService,
)
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationSources,
)
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
from policyengine_api.services.v2.policies.database_session import (
    PolicyDatabaseSession,
)
from policyengine_api.services.v2.policies.services import V2PolicyService
from tests.fixtures.database_sessions import drop_tables, sqlite_v2_sessions
from tests.fixtures.household_calculation_documents import JOB_ID
from tests.fixtures.simulation_service_requests import installed_versions
from tests.unit.v2.household_calculation_support import FakeSimulation

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

RUNNING_VERSION = "6.10.0"
EARLIER_VERSION = "6.9.0"
KEPT_PARAMETER = "gov.example.rate"
REMOVED_PARAMETER = "gov.example.removed_rate"
KEPT_ASSUMPTION = "gov.simulation.example_elasticity"
REMOVED_ASSUMPTION = "gov.simulation.removed_elasticity"
CALCULATIONS = "/v2/household-calculations"
STORED_AT = datetime(2026, 11, 10, tzinfo=UTC)


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    # Every Session shares one connection, so the route's worker thread reads
    # the same in-memory database.
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def _catalog_version(
    session: Session, model: TaxBenefitModel, version: str, names: list[str]
) -> dict[str, Any]:
    """Store a catalog version with these parameters, keyed by name.

    Model assumptions are ``dynamic_parameters`` rows and the others
    ``parameters`` rows, as catalog publication stores them (C1 · 50).
    """
    model_version = TaxBenefitModelVersion(
        model=model, version=version, current_law_id=1, metadata_time_periods=[2026]
    )
    parameters = {
        name: (DynamicParameter if name.startswith("gov.simulation.") else Parameter)(
            name=name, tax_benefit_model_version=model_version
        )
        for name in names
    }
    session.add(model_version)
    session.add_all(parameters.values())
    session.flush()
    return parameters


def _dynamic(
    session: Session,
    parameters: dict[str, Any],
    hash_seed: str,
    *,
    country_id: str = "us",
):
    model_version = next(iter(parameters.values())).tax_benefit_model_version
    dynamic = Dynamic(
        country_id=country_id,
        tax_benefit_model_id=model_version.model_id,
        tax_benefit_model_version_id=model_version.id,
        canonicalization_version=1,
        content_hash=hash_seed * 64,
        created_at=STORED_AT,
        updated_at=STORED_AT,
    )
    session.add(dynamic)
    session.flush()
    session.add_all(
        DynamicParameterValue(
            dynamic_parameter_id=parameter.id,
            value_json=0.1,
            start_date=STORED_AT,
            dynamic_id=dynamic.id,
        )
        for name, parameter in parameters.items()
        if name.startswith("gov.simulation.")
    )
    return dynamic


def _policy(session: Session, parameters: dict[str, Parameter], hash_seed: str):
    model_version = next(iter(parameters.values())).tax_benefit_model_version
    policy = Policy(
        country_id="us",
        tax_benefit_model_id=model_version.model_id,
        tax_benefit_model_version_id=model_version.id,
        canonicalization_version=1,
        content_hash=hash_seed * 64,
        created_at=STORED_AT,
        updated_at=STORED_AT,
    )
    session.add(policy)
    session.flush()
    session.add_all(
        ParameterValue(
            parameter_id=parameter.id,
            value_json=0.2,
            start_date=STORED_AT,
            policy_id=policy.id,
        )
        for name, parameter in parameters.items()
        if not name.startswith("gov.simulation.")
    )
    return policy


def _uk_dynamic(session: Session) -> Dynamic:
    """Store the UK, a UK catalog version and a dynamic of it."""
    session.add(Country(id="uk", household_enabled=True, society_wide_enabled=True))
    model = TaxBenefitModel(name="policyengine-uk")
    parameters = _catalog_version(session, model, RUNNING_VERSION, [KEPT_ASSUMPTION])
    return _dynamic(session, parameters, "e", country_id="uk")


@pytest.fixture
def stored(sessions) -> dict[str, object]:
    """Store the US, a household, and a policy and a dynamic on two catalog versions."""
    with sessions() as session:
        session.add(Country(id="us", household_enabled=True, society_wide_enabled=True))
        model = TaxBenefitModel(name="policyengine-us")
        earlier = _catalog_version(
            session,
            model,
            EARLIER_VERSION,
            [KEPT_PARAMETER, REMOVED_PARAMETER, KEPT_ASSUMPTION, REMOVED_ASSUMPTION],
        )
        running = _catalog_version(
            session, model, RUNNING_VERSION, [KEPT_PARAMETER, KEPT_ASSUMPTION]
        )
        household = Household(
            country_id="us",
            default_year=2026,
            household_data={"people": []},
            canonicalization_version=1,
            content_hash="c" * 64,
        )
        session.add(household)
        rows = {
            "household": household,
            "earlier_policy": _policy(session, earlier, "a"),
            "running_policy": _policy(session, running, "b"),
            "earlier_dynamic": _dynamic(session, earlier, "c"),
            "running_dynamic": _dynamic(session, running, "d"),
            "uk_dynamic": _uk_dynamic(session),
        }
        session.commit()
    return {name: row.id for name, row in rows.items()}


def _sources(
    sessions: sessionmaker[Session], *, running_version: str = RUNNING_VERSION
) -> HouseholdCalculationSources:
    """Read the countries, households, policies and dynamics from ``sessions``.

    ``running_version`` is the .py version whose catalog the policy and
    dynamic checks select.
    """
    return HouseholdCalculationSources(
        countries=V2CountryService(CountryDatabaseSession(sessions)),
        households=V2HouseholdService(HouseholdDatabaseSession(sessions)),
        policies=V2PolicyService(
            PolicyDatabaseSession(sessions),
            running_policyengine_version=running_version,
        ),
        dynamics=V2DynamicService(
            DynamicDatabaseSession(sessions),
            running_policyengine_version=running_version,
        ),
    )


def _route_client(
    service_factory: Callable[[], V2HouseholdCalculationService],
) -> TestClient:
    """Serve the routes with this household calculation service."""
    dependencies = NativeRouteDependencies(
        readiness_probe=lambda: True,
        gateway_client_factory=lambda: None,
        metadata_reader_factory=lambda: None,
        v2_household_calculation_service_factory=service_factory,
    )
    settings = RouteImplementationSettings(
        health=RouteImplementation.FLASK_FALLBACK,
        specification=RouteImplementation.FLASK_FALLBACK,
        metadata=RouteImplementation.FLASK_FALLBACK,
    )
    return TestClient(
        create_asgi_app(
            Flask(__name__), dependencies=dependencies, route_settings=settings
        ),
        raise_server_exceptions=False,
    )


@pytest.fixture
def simulation() -> FakeSimulation:
    return FakeSimulation()


@pytest.fixture
def client(sessions, simulation) -> TestClient:
    def service() -> V2HouseholdCalculationService:
        return V2HouseholdCalculationService(
            sources=_sources(sessions),
            database_session=HouseholdCalculationDatabaseSession(sessions),
            simulation_factory=lambda: simulation,
        )

    return _route_client(service)


def _body(stored, policy: str | None) -> dict[str, object]:
    return {
        "country_id": "us",
        "household_id": str(stored["household"]),
        "policy_id": None if policy is None else str(stored[policy]),
    }


def test_a_stored_household_is_submitted_after_the_database_backed_checks(
    client, stored, simulation
) -> None:
    response = client.post(CALCULATIONS, json=_body(stored, "running_policy"))

    assert response.status_code == 202
    assert response.json()["result"]["item"]["calculation_id"] == str(JOB_ID)
    (sent,) = simulation.submissions
    assert sent.policy_id == stored["running_policy"]


def test_a_policy_setting_parameters_the_running_catalog_lacks_is_refused(
    client, stored, simulation
) -> None:
    response = client.post(CALCULATIONS, json=_body(stored, "earlier_policy"))

    assert response.status_code == 422
    assert response.json()["code"] == "missing_parameters"
    assert response.json()["missing_parameters"] == [REMOVED_PARAMETER]
    assert simulation.submissions == []


def test_a_dynamic_stored_on_the_running_catalog_is_submitted(
    client, stored, simulation
) -> None:
    body = {
        **_body(stored, "running_policy"),
        "dynamic_id": str(stored["running_dynamic"]),
    }

    response = client.post(CALCULATIONS, json=body)

    assert response.status_code == 202
    assert response.json()["result"]["item"]["dynamic_id"] == str(
        stored["running_dynamic"]
    )
    (sent,) = simulation.submissions
    assert sent.dynamic_id == stored["running_dynamic"]


def test_a_dynamic_setting_parameters_the_running_catalog_lacks_is_refused(
    client, stored, simulation
) -> None:
    body = {**_body(stored, None), "dynamic_id": str(stored["earlier_dynamic"])}

    response = client.post(CALCULATIONS, json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "missing_parameters"
    assert response.json()["missing_parameters"] == [REMOVED_ASSUMPTION]
    assert response.json()["message"].startswith(
        f"Dynamic {stored['earlier_dynamic']} sets"
    )
    assert simulation.submissions == []


def test_another_countrys_dynamic_is_not_found_in_the_database(
    client, stored, simulation
) -> None:
    body = {**_body(stored, "running_policy"), "dynamic_id": str(stored["uk_dynamic"])}

    response = client.post(CALCULATIONS, json=body)

    assert response.status_code == 404
    assert str(stored["uk_dynamic"]) in response.json()["message"]
    assert simulation.submissions == []


def test_an_unknown_dynamic_is_not_found_in_the_database(
    client, stored, simulation
) -> None:
    body = {**_body(stored, "running_policy"), "dynamic_id": str(uuid4())}

    response = client.post(CALCULATIONS, json=body)

    assert response.status_code == 404
    assert simulation.submissions == []


def test_an_unknown_household_is_not_found_in_the_database(
    client, stored, simulation
) -> None:
    body = {**_body(stored, None), "household_id": str(uuid4())}

    response = client.post(CALCULATIONS, json=body)

    assert response.status_code == 404
    assert simulation.submissions == []


def test_a_catalog_that_cannot_be_queried_answers_503(
    sessions, client, stored, simulation
) -> None:
    # The policy check's catalog query reads this table; nothing else does.
    with sessions.begin() as session:
        drop_tables(session, TaxBenefitModelVersion)

    response = client.post(CALCULATIONS, json=_body(stored, "running_policy"))

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "message": "V2 household calculation storage is unavailable",
    }
    assert simulation.submissions == []


GATEWAY_AND_ENTRYPOINT_VARIABLES = (
    "GATEWAY_AUTH_ISSUER",
    "GATEWAY_AUTH_AUDIENCE",
    "GATEWAY_AUTH_CLIENT_ID",
    "GATEWAY_AUTH_CLIENT_SECRET",
    "GATEWAY_AUTH_CLIENT_SECRET_RESOURCE",
    "GATEWAY_AUTH_REQUIRED",
    "SIM_ENTRYPOINT",
)


class SimulationRecorder:
    """The simulation service, answering every submission as scripted.

    It answers 202 with the new job unless ``status_code`` and ``content``
    say otherwise, and records each request.
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status_code = 202
        self.content = json.dumps({"job_id": str(JOB_ID), "status": "pending"})
        self.transport_error: type[httpx.TransportError] | None = None

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.transport_error is not None:
            msg = "the transport failed"
            raise self.transport_error(msg, request=request)
        return httpx.Response(self.status_code, content=self.content)


@pytest.fixture
def simulation_recorder(monkeypatch) -> SimulationRecorder:
    """Configure the Cloud Run simulation service, with no gateway credentials."""
    for name in GATEWAY_AND_ENTRYPOINT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SIMULATION_ENTRYPOINT_URL", "https://simulation.example.test")
    return SimulationRecorder()


@pytest.fixture
def client_with_simulation_client(sessions, simulation_recorder) -> TestClient:
    """Serve the route with the real simulation client over a recording transport."""
    transport = httpx.MockTransport(simulation_recorder.answer)

    def service() -> V2HouseholdCalculationService:
        return V2HouseholdCalculationService(
            sources=_sources(sessions),
            database_session=HouseholdCalculationDatabaseSession(sessions),
            simulation_factory=lambda: (
                SimulationHouseholdCalculationClient.from_environment(
                    transport=transport
                )
            ),
        )

    return _route_client(service)


def test_the_submission_carries_the_request_and_callers_observability_ids(
    client_with_simulation_client, stored, simulation_recorder
) -> None:
    observability_id = str(uuid4())

    response = client_with_simulation_client.post(
        CALCULATIONS,
        json=_body(stored, "running_policy"),
        headers={OBSERVABILITY_ID_HEADER: observability_id},
    )

    assert response.status_code == 202
    (sent,) = simulation_recorder.requests
    assert str(sent.url) == "https://simulation.example.test/household-calculations"
    assert sent.headers[REQUEST_ID_HEADER] == response.headers[REQUEST_ID_HEADER]
    assert sent.headers[OBSERVABILITY_ID_HEADER] == observability_id
    # The 202 returns the ID the simulation service received.
    assert response.headers[OBSERVABILITY_ID_HEADER] == observability_id


def test_a_submission_without_an_observability_id_is_given_one(
    client_with_simulation_client, stored, simulation_recorder
) -> None:
    response = client_with_simulation_client.post(
        CALCULATIONS, json=_body(stored, None)
    )

    assert response.status_code == 202
    (sent,) = simulation_recorder.requests
    assert UUID(sent.headers[OBSERVABILITY_ID_HEADER])
    assert (
        response.headers[OBSERVABILITY_ID_HEADER]
        == (sent.headers[OBSERVABILITY_ID_HEADER])
    )


def test_a_refusal_before_sim_is_called_echoes_no_observability_id(
    client_with_simulation_client, stored, simulation_recorder
) -> None:
    # As the Flask household routes do, a refused request binds no ID, so even
    # the caller's is not returned.
    body = {**_body(stored, None), "household_id": str(uuid4())}

    response = client_with_simulation_client.post(
        CALCULATIONS, json=body, headers={OBSERVABILITY_ID_HEADER: str(uuid4())}
    )

    assert response.status_code == 404
    assert simulation_recorder.requests == []
    assert OBSERVABILITY_ID_HEADER not in response.headers


@pytest.mark.parametrize(
    ("simulation_answer", "status_code"),
    [
        pytest.param(
            (
                422,
                {"detail": [{"loc": ["body", "spm"], "msg": "refused", "type": "x"}]},
            ),
            422,
            id="refused-data",
        ),
        pytest.param(
            (503, {"code": "database_unavailable", "detail": "down"}),
            503,
            id="unavailable",
        ),
        pytest.param(
            (500, {"code": "internal_error", "detail": "failed"}), 502, id="failed"
        ),
        pytest.param((202, {"unexpected": True}), 502, id="unreadable-202"),
        pytest.param(
            (409, {"code": "job_exists", "detail": "exists"}),
            502,
            id="unexpected-status",
        ),
        pytest.param((503, {"detail": "Service Unavailable"}), 502, id="proxy-503"),
    ],
)
def test_an_answer_after_sim_was_called_returns_the_observability_id(
    client_with_simulation_client,
    stored,
    simulation_recorder,
    simulation_answer,
    status_code,
) -> None:
    simulation_status, simulation_body = simulation_answer
    simulation_recorder.status_code = simulation_status
    simulation_recorder.content = json.dumps(simulation_body)

    response = client_with_simulation_client.post(
        CALCULATIONS, json=_body(stored, None)
    )

    assert response.status_code == status_code
    (sent,) = simulation_recorder.requests
    assert (
        response.headers[OBSERVABILITY_ID_HEADER]
        == (sent.headers[OBSERVABILITY_ID_HEADER])
    )


@pytest.mark.parametrize(
    ("transport_error", "status_code"),
    [(httpx.ConnectError, 503), (httpx.ReadTimeout, 502)],
    ids=["connection-never-made", "answer-lost"],
)
def test_a_failed_attempt_returns_the_attempts_observability_id(
    client_with_simulation_client,
    stored,
    simulation_recorder,
    transport_error,
    status_code,
) -> None:
    simulation_recorder.transport_error = transport_error

    response = client_with_simulation_client.post(
        CALCULATIONS, json=_body(stored, None)
    )

    assert response.status_code == status_code
    (attempted,) = simulation_recorder.requests
    assert (
        response.headers[OBSERVABILITY_ID_HEADER]
        == (attempted.headers[OBSERVABILITY_ID_HEADER])
    )


def test_a_dynamic_is_sent_to_the_simulation_service_only_when_named(
    client_with_simulation_client, stored, simulation_recorder
) -> None:
    with_dynamic = {
        **_body(stored, "running_policy"),
        "dynamic_id": str(stored["running_dynamic"]),
    }

    named = client_with_simulation_client.post(CALCULATIONS, json=with_dynamic)
    unnamed = client_with_simulation_client.post(
        CALCULATIONS, json=_body(stored, "running_policy")
    )

    assert [named.status_code, unnamed.status_code] == [202, 202]
    sent_with, sent_without = (
        json.loads(request.content) for request in simulation_recorder.requests
    )
    assert sent_with["dynamic_id"] == str(stored["running_dynamic"])
    assert "dynamic_id" not in sent_without


# A household given in the request rather than stored, with one plain value
# per variable: the inline form of the request.
INLINE_HOUSEHOLD = {
    "people": {"you": {"age": 40, "employment_income": 30_000}},
    "tax_units": {"your tax unit": {"members": ["you"], "income_tax": None}},
    "households": {
        "your household": {"members": ["you"], "household_net_income": None}
    },
}
INLINE_YEAR = 2026
WHOLE_PERIOD = "2026-01-01.2100-12-31"


def _inline_body(**changes: object) -> dict[str, object]:
    body: dict[str, object] = {
        "country_id": "us",
        "year": INLINE_YEAR,
        "household": INLINE_HOUSEHOLD,
    }
    body.update(changes)
    return body


def _row_counts(sessions: sessionmaker[Session]) -> dict[str, int]:
    """Count the stored households, policies and user-household associations."""
    with sessions() as session:
        return {
            model.__name__: session.execute(
                select(func.count()).select_from(model)
            ).scalar_one()
            for model in (Household, Policy, UserHouseholdAssociation)
        }


def test_an_inline_household_is_sent_to_sim_and_nothing_is_stored(
    sessions, client_with_simulation_client, stored, simulation_recorder
) -> None:
    stored_before = _row_counts(sessions)
    policy = {
        KEPT_PARAMETER: {WHOLE_PERIOD: 0.3},
        # A model assumption, which /calculate accepts in a policy too.
        KEPT_ASSUMPTION: {WHOLE_PERIOD: 0.2},
    }
    axes = [[{"name": "employment_income", "count": 3, "min": 0, "max": 60_000}]]

    spm = {"geography_kind": "national"}

    response = client_with_simulation_client.post(
        CALCULATIONS,
        json=_inline_body(
            policy=policy, axes=axes, add_missing_variables=True, spm=spm
        ),
    )

    assert response.status_code == 202
    assert response.json()["result"]["item"] == {
        "calculation_id": str(JOB_ID),
        "status": "pending",
        "country_id": "us",
        "household_id": None,
        "policy_id": None,
        "dynamic_id": None,
        "year": INLINE_YEAR,
    }
    (request,) = simulation_recorder.requests
    assert json.loads(request.content) == {
        "country": "us",
        "household": INLINE_HOUSEHOLD,
        "year": INLINE_YEAR,
        "policy": policy,
        "add_missing_variables": True,
        "axes": axes,
        "spm": spm,
        **installed_versions("us"),
    }
    assert _row_counts(sessions) == stored_before


@pytest.mark.parametrize(
    "policy_changes",
    [pytest.param({}, id="omitted"), pytest.param({"policy": None}, id="null")],
)
def test_an_inline_household_without_a_policy_is_sent_as_current_law(
    client_with_simulation_client, stored, simulation_recorder, policy_changes
) -> None:
    response = client_with_simulation_client.post(
        CALCULATIONS, json=_inline_body(**policy_changes)
    )

    assert response.status_code == 202
    (request,) = simulation_recorder.requests
    assert json.loads(request.content) == {
        "country": "us",
        "household": INLINE_HOUSEHOLD,
        "year": INLINE_YEAR,
        "add_missing_variables": False,
        **installed_versions("us"),
    }


def test_an_inline_policy_setting_parameters_the_running_catalog_lacks_is_refused(
    client, stored, simulation
) -> None:
    policy = {
        name: {WHOLE_PERIOD: 0.1}
        for name in (KEPT_PARAMETER, REMOVED_PARAMETER, REMOVED_ASSUMPTION)
    }

    response = client.post(CALCULATIONS, json=_inline_body(policy=policy))

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            "The policy sets parameters the running catalog version does not "
            f"have: {REMOVED_PARAMETER}, {REMOVED_ASSUMPTION}"
        ),
        "code": "missing_parameters",
        "missing_parameters": [REMOVED_PARAMETER, REMOVED_ASSUMPTION],
    }
    assert simulation.submissions == []


def test_an_inline_value_keyed_by_months_of_the_year_is_sent_unchanged(
    client_with_simulation_client, stored, simulation_recorder
) -> None:
    household = {
        "people": {
            "you": {
                "age": 40,
                "employment_income": {"2026-01": 4_000, "2026-02": 4_000.5},
            }
        },
        "spm_units": {
            "your spm unit": {
                "members": ["you"],
                "snap": {"2026-01": None, "2026-02": None},
            }
        },
        "households": {
            "your household": {"members": ["you"], "household_net_income": None}
        },
    }

    response = client_with_simulation_client.post(
        CALCULATIONS, json=_inline_body(household=household)
    )

    assert response.status_code == 202
    (request,) = simulation_recorder.requests
    sent = json.loads(request.content)["household"]
    assert sent == household
    assert list(sent["people"]["you"]["employment_income"]) == ["2026-01", "2026-02"]


def _with_income(income: object) -> dict[str, object]:
    """Return the inline household with the person's income given as ``income``."""
    return {
        **INLINE_HOUSEHOLD,
        "people": {"you": {"age": 40, "employment_income": income}},
    }


INCOME_LOCATION = "household.people.you.employment_income"


@pytest.mark.parametrize(
    ("household", "location"),
    [
        pytest.param(
            {**INLINE_HOUSEHOLD, "people": {"you": {"age": {"2026": 40}}}},
            "household.people.you.age",
            id="a person's input by year",
        ),
        pytest.param(
            {
                **INLINE_HOUSEHOLD,
                "households": {
                    "your household": {
                        "members": ["you"],
                        "household_net_income": {"2026": None},
                    }
                },
            },
            "household.households.your household.household_net_income",
            id="a group's requested output by year",
        ),
        pytest.param(
            _with_income({"2027-01": 4_000}),
            INCOME_LOCATION,
            id="months of another year",
        ),
        pytest.param(
            _with_income({"2026": 48_000, "2026-01": 4_000}),
            INCOME_LOCATION,
            id="the year and a month",
        ),
        pytest.param(
            _with_income({"month:2026-01:1": 4_000}),
            INCOME_LOCATION,
            id="a month written another way",
        ),
        pytest.param(
            _with_income({"2026-13": 4_000}), INCOME_LOCATION, id="no such month"
        ),
        pytest.param(_with_income({}), INCOME_LOCATION, id="no period"),
        pytest.param(
            _with_income({"2026-01": {"2025": 4_000}}),
            INCOME_LOCATION,
            id="a month's value by another period",
        ),
        pytest.param(
            _with_income({"2026-01": 4_000, "2026-02": {}}),
            INCOME_LOCATION,
            id="a month's value with no period",
        ),
        pytest.param(
            _with_income({"2026-01": [1, 2]}),
            INCOME_LOCATION,
            id="a month's values as a list",
        ),
        pytest.param(
            _with_income({"2026-01": 4_000, "2026-02": [4_000]}),
            INCOME_LOCATION,
            id="a later month's value as a list",
        ),
    ],
)
def test_an_inline_value_given_by_another_period_is_refused(
    client, stored, simulation, household, location
) -> None:
    response = client.post(CALCULATIONS, json=_inline_body(household=household))

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            f"{location} is neither one plain value nor values by month of "
            f"{INLINE_YEAR}. An inline household gives each variable one plain "
            f"value for the request's year, {INLINE_YEAR}, or one plain value "
            f"for each month of that year it names, keyed like {INLINE_YEAR}-01."
        ),
    }
    assert simulation.submissions == []


def test_axes_inside_an_inline_household_are_refused(
    client, stored, simulation
) -> None:
    axes = [[{"name": "employment_income", "count": 3, "min": 0, "max": 60_000}]]

    response = client.post(
        CALCULATIONS, json=_inline_body(household={**INLINE_HOUSEHOLD, "axes": axes})
    )

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            "household.axes is not accepted: send the axes in the request's axes field."
        ),
    }
    assert simulation.submissions == []


@pytest.mark.parametrize("period", ["2027", "2026-01", 2025])
def test_an_inline_axis_in_another_period_than_the_year_is_refused(
    client, stored, simulation, period
) -> None:
    axes = [
        [{"name": "employment_income", "count": 3, "min": 0, "max": 60_000}],
        [
            {"name": "age", "count": 2, "min": 20, "max": 60},
            {
                "name": "pension_income",
                "count": 2,
                "min": 0,
                "max": 10_000,
                "period": period,
            },
        ],
    ]

    response = client.post(CALCULATIONS, json=_inline_body(axes=axes))

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            f"axes[1][1].period is {period!r}. An inline household's axes vary "
            f"the request's year: give no period, or {INLINE_YEAR}."
        ),
    }
    assert simulation.submissions == []


@pytest.mark.parametrize(
    "period",
    [
        pytest.param("2026", id="year-as-text"),
        pytest.param(2026, id="year-as-number"),
        pytest.param(None, id="no-period"),
    ],
)
def test_an_inline_axis_in_the_year_is_submitted(
    client, stored, simulation, period
) -> None:
    axes = [
        [
            {
                "name": "employment_income",
                "count": 3,
                "min": 0,
                "max": 60_000,
                "period": period,
            }
        ]
    ]

    response = client.post(CALCULATIONS, json=_inline_body(axes=axes))

    assert response.status_code == 202
    (sent,) = simulation.submissions
    assert sent.year == INLINE_YEAR
    assert sent.household == INLINE_HOUSEHOLD


def test_an_inline_policy_passes_when_the_running_version_has_no_catalog(
    sessions, stored, simulation
) -> None:
    def service() -> V2HouseholdCalculationService:
        return V2HouseholdCalculationService(
            sources=_sources(sessions, running_version="9.9.9"),
            database_session=HouseholdCalculationDatabaseSession(sessions),
            simulation_factory=lambda: simulation,
        )

    response = _route_client(service).post(
        CALCULATIONS,
        json=_inline_body(policy={REMOVED_PARAMETER: {WHOLE_PERIOD: 0.1}}),
    )

    assert response.status_code == 202
    (sent,) = simulation.submissions
    assert sent.policy == {REMOVED_PARAMETER: {WHOLE_PERIOD: 0.1}}


def test_an_inline_household_in_a_country_without_household_calculations_is_refused(
    sessions, client, stored, simulation
) -> None:
    with sessions.begin() as session:
        country = session.get(Country, "us")
        # Society-wide reports need household calculations, so both go.
        country.society_wide_enabled = False
        country.household_enabled = False

    response = client.post(CALCULATIONS, json=_inline_body())

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": "Household calculations are not available for country us.",
    }
    assert simulation.submissions == []


def test_an_inline_policy_whose_catalog_cannot_be_queried_answers_503(
    sessions, client, stored, simulation
) -> None:
    with sessions.begin() as session:
        drop_tables(session, TaxBenefitModelVersion)

    response = client.post(
        CALCULATIONS, json=_inline_body(policy={KEPT_PARAMETER: {WHOLE_PERIOD: 0.3}})
    )

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "message": "V2 household calculation storage is unavailable",
    }
    assert simulation.submissions == []


def test_an_inline_household_with_text_for_a_number_is_refused(
    client, stored, simulation
) -> None:
    household = {"people": {"you": {"age": 40, "employment_income": "12 apples"}}}

    response = client.post(CALCULATIONS, json=_inline_body(household=household))

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            "Value at `household.people.you.employment_income` must be a number, "
            "but it is text."
        ),
    }
    assert simulation.submissions == []

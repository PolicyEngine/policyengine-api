"""A household calculation's list of variables: its limits, its check, what is sent.

A calculation may list the variables to calculate (``variables``). The list
holds at most 10,000 distinct names and is not given together with
``add_missing_variables: true``. Before anything is sent, each name is
checked against the running catalog version, the one policy parameters are
checked against; the simulation service is sent the list as given, and a
calculation without one is sent as before. The route tests read SQLite
copies of the v2 tables through the database-backed services; only the
simulation service is a stand-in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from flask import Flask
from pydantic import BaseModel, ValidationError

from policyengine_api.asgi_factory import create_asgi_app
from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.models import (
    Country,
    Household,
    TaxBenefitModel,
    TaxBenefitModelVersion,
    Variable,
)
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.libs.simulation_household_calculations import (
    household_calculation_request,
)
from policyengine_api.migration_flags import (
    RouteImplementation,
    RouteImplementationSettings,
)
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
    HouseholdCalculationInput,
    HouseholdCalculationSources,
    InlineHouseholdCalculationInput,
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
from tests.unit.v2.household_calculation_support import HOUSEHOLD_ID, FakeSimulation

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

CALCULATIONS = "/v2/household-calculations"
EARLIER_VERSION = "0.0.1"
# The running catalog version's variables, and one only an earlier version has.
RUNNING_VARIABLES = ("employment_income", "household_net_income", "snap")
REMOVED_VARIABLE = "removed_benefit"
MAXIMUM_LISTED_VARIABLES = 10_000
# The longest variable name the simulation service's household contract takes.
MAXIMUM_VARIABLE_NAME_LENGTH = 255
INLINE_HOUSEHOLD = {
    "people": {"you": {"age": 40}},
    "households": {"your household": {"members": ["you"]}},
}
INVALID_REQUEST = {"status": "error", "message": "Invalid API v2 request"}
ModelT = TypeVar("ModelT", bound=BaseModel)


def _stored_fields(**changes: object) -> dict[str, object]:
    fields: dict[str, object] = {"country_id": "us", "household_id": str(HOUSEHOLD_ID)}
    fields.update(changes)
    return fields


def _inline_fields(**changes: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "country_id": "us",
        "year": 2026,
        "household": INLINE_HOUSEHOLD,
    }
    fields.update(changes)
    return fields


# Each request form: its service input type and a body of that form.
FORMS = {
    "stored": (HouseholdCalculationInput, _stored_fields),
    "inline": (InlineHouseholdCalculationInput, _inline_fields),
}


def _refusals(model: type[BaseModel], fields: dict[str, object]) -> list[Any]:
    """Return the validation errors refusing ``fields``, none when they are accepted."""
    try:
        model.model_validate(fields)
    except ValidationError as refusal:
        return refusal.errors(include_url=False, include_input=False)
    return []


def _accepted(model: type[ModelT], fields: dict[str, object]) -> ModelT:
    """Return ``fields`` as ``model``, asserting first that nothing refuses them."""
    refusals = _refusals(model, fields)
    assert refusals == [], refusals
    return model.model_validate(fields)


def _names(count: int) -> list[str]:
    return [f"variable_{index}" for index in range(count)]


@pytest.mark.parametrize("form", list(FORMS))
def test_a_calculation_lists_its_variables_in_the_order_given(form: str) -> None:
    model, fields = FORMS[form]

    calculation = _accepted(model, fields(variables=["snap", "eitc"]))

    assert calculation.model_dump().get("variables") == ["snap", "eitc"]


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize(
    "changes", [{}, {"variables": None}], ids=["omitted", "explicit-null"]
)
def test_a_calculation_without_a_list_lists_no_variables(
    form: str, changes: dict[str, object]
) -> None:
    model, fields = FORMS[form]

    calculation = _accepted(model, fields(**changes))

    assert calculation.model_dump().get("variables", "absent") is None


def test_an_empty_list_of_variables_is_accepted() -> None:
    calculation = _accepted(HouseholdCalculationInput, _stored_fields(variables=[]))

    assert calculation.model_dump().get("variables") == []


def test_a_list_of_the_simulation_services_maximum_length_is_accepted() -> None:
    names = _names(MAXIMUM_LISTED_VARIABLES)

    calculation = _accepted(HouseholdCalculationInput, _stored_fields(variables=names))

    assert calculation.model_dump().get("variables") == names


def test_a_list_longer_than_the_simulation_services_maximum_is_refused() -> None:
    refusals = _refusals(
        HouseholdCalculationInput,
        _stored_fields(variables=_names(MAXIMUM_LISTED_VARIABLES + 1)),
    )

    assert [(refusal["loc"], refusal["type"]) for refusal in refusals] == [
        (("variables",), "too_long")
    ]


@pytest.mark.parametrize("form", list(FORMS))
def test_a_variable_listed_twice_is_refused_by_name(form: str) -> None:
    model, fields = FORMS[form]

    refusals = _refusals(model, fields(variables=["snap", "eitc", "snap"]))

    assert [refusal["loc"] for refusal in refusals] == [("variables",)]
    assert "snap" in refusals[0]["msg"]
    assert "more than once" in refusals[0]["msg"]


@pytest.mark.parametrize("form", list(FORMS))
def test_a_list_with_add_missing_variables_true_is_refused(form: str) -> None:
    model, fields = FORMS[form]

    refusals = _refusals(model, fields(add_missing_variables=True, variables=["snap"]))

    assert [refusal["loc"] for refusal in refusals] == [("variables",)]
    assert "add_missing_variables" in refusals[0]["msg"]


def test_a_list_with_add_missing_variables_false_is_accepted() -> None:
    calculation = _accepted(
        HouseholdCalculationInput,
        _stored_fields(add_missing_variables=False, variables=["snap"]),
    )

    assert calculation.model_dump().get("variables") == ["snap"]


def test_an_empty_variable_name_is_refused() -> None:
    refusals = _refusals(HouseholdCalculationInput, _stored_fields(variables=[""]))

    assert [(refusal["loc"], refusal["type"]) for refusal in refusals] == [
        (("variables", 0), "string_too_short")
    ]


def test_a_name_longer_than_the_simulation_service_takes_is_refused() -> None:
    longest_name = "v" * MAXIMUM_VARIABLE_NAME_LENGTH

    longest_refusals = _refusals(
        HouseholdCalculationInput, _stored_fields(variables=[longest_name])
    )
    longer_refusals = _refusals(
        HouseholdCalculationInput, _stored_fields(variables=[f"{longest_name}v"])
    )

    assert longest_refusals == []
    assert [(refusal["loc"], refusal["type"]) for refusal in longer_refusals] == [
        (("variables", 0), "string_too_long")
    ]


@pytest.mark.parametrize("form", list(FORMS))
def test_a_name_holding_a_nul_character_is_refused(form: str) -> None:
    # PostgreSQL text can't hold NUL, so no catalog variable is named with
    # one, and the catalog query would fail on it as on a storage outage.
    model, fields = FORMS[form]

    refusals = _refusals(model, fields(variables=["snap", "sn\x00ap"]))

    assert [refusal["loc"] for refusal in refusals] == [("variables",)]
    assert "NUL" in refusals[0]["msg"]


@pytest.mark.parametrize("form", list(FORMS))
def test_listed_variables_are_sent_to_the_simulation_service(form: str) -> None:
    model, fields = FORMS[form]
    calculation = _accepted(model, fields(variables=["snap", "eitc"]))

    body = household_calculation_request(calculation)

    assert body.get("variables") == ["snap", "eitc"]
    assert body["add_missing_variables"] is False


@pytest.mark.parametrize("form", list(FORMS))
@pytest.mark.parametrize(
    "changes", [{}, {"variables": None}], ids=["omitted", "explicit-null"]
)
def test_a_calculation_without_a_list_sends_none(
    form: str, changes: dict[str, object]
) -> None:
    model, fields = FORMS[form]
    calculation = _accepted(model, fields(**changes))

    body = household_calculation_request(calculation)

    assert "variables" not in body


@pytest.fixture
def sessions() -> Iterator[sessionmaker[Session]]:
    # Every Session shares one connection, so the route's worker thread reads
    # the same in-memory database.
    with sqlite_v2_sessions() as session_factory:
        yield session_factory


def _catalog_version(
    session: Session, model: TaxBenefitModel, version: str, names: tuple[str, ...]
) -> None:
    """Store a US catalog version with these variables."""
    model_version = TaxBenefitModelVersion(
        model=model, version=version, current_law_id=1, metadata_time_periods=[2026]
    )
    session.add(model_version)
    session.add_all(
        Variable(name=name, entity="person", tax_benefit_model_version=model_version)
        for name in names
    )


def _store(sessions: sessionmaker[Session], *, running_catalog: bool = True) -> None:
    """Store the US, its household, and an earlier and the running catalog version.

    Without ``running_catalog``, the running .py version has no published
    catalog, only the earlier one.
    """
    with sessions() as session:
        session.add(Country(id="us", household_enabled=True, society_wide_enabled=True))
        session.add(
            Household(
                id=HOUSEHOLD_ID,
                country_id="us",
                default_year=2026,
                household_data={"people": []},
                canonicalization_version=1,
                content_hash="c" * 64,
            )
        )
        model = TaxBenefitModel(name="policyengine-us")
        _catalog_version(
            session, model, EARLIER_VERSION, (*RUNNING_VARIABLES, REMOVED_VARIABLE)
        )
        if running_catalog:
            _catalog_version(session, model, POLICYENGINE_VERSION, RUNNING_VARIABLES)
        session.commit()


@pytest.fixture
def simulation() -> FakeSimulation:
    return FakeSimulation()


@pytest.fixture
def client(sessions, simulation) -> TestClient:
    """Serve the routes on the database-backed services, with the stand-in service."""

    def service() -> V2HouseholdCalculationService:
        return V2HouseholdCalculationService(
            sources=HouseholdCalculationSources(
                countries=V2CountryService(CountryDatabaseSession(sessions)),
                households=V2HouseholdService(HouseholdDatabaseSession(sessions)),
                policies=V2PolicyService(
                    PolicyDatabaseSession(sessions),
                    running_policyengine_version=POLICYENGINE_VERSION,
                ),
                dynamics=V2DynamicService(
                    DynamicDatabaseSession(sessions),
                    running_policyengine_version=POLICYENGINE_VERSION,
                ),
            ),
            database_session=HouseholdCalculationDatabaseSession(sessions),
            simulation_factory=lambda: simulation,
        )

    dependencies = NativeRouteDependencies(
        readiness_probe=lambda: True,
        gateway_client_factory=lambda: None,
        metadata_reader_factory=lambda: None,
        v2_household_calculation_service_factory=service,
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


@pytest.mark.parametrize("form", list(FORMS))
def test_variables_the_running_catalog_has_are_sent(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions)
    _, fields = FORMS[form]

    response = client.post(
        CALCULATIONS, json=fields(variables=["snap", "household_net_income"])
    )

    assert response.status_code == 202, response.json()
    (sent,) = simulation.submissions
    assert sent.model_dump().get("variables") == ["snap", "household_net_income"]


@pytest.mark.parametrize("form", list(FORMS))
def test_variables_the_running_catalog_lacks_are_refused_by_name(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions)
    _, fields = FORMS[form]

    response = client.post(
        CALCULATIONS,
        json=fields(variables=["snap", "not_a_variable", REMOVED_VARIABLE]),
    )

    assert response.status_code == 422
    assert response.json() == {
        "status": "error",
        "message": (
            "The calculation lists variables the running catalog version does "
            f"not have: not_a_variable, {REMOVED_VARIABLE}"
        ),
        "code": "unknown_variables",
        "unknown_variables": ["not_a_variable", REMOVED_VARIABLE],
    }
    assert simulation.submissions == []


def test_an_unknown_household_is_not_found_before_variables_are_checked(
    client, sessions, simulation
) -> None:
    _store(sessions)

    response = client.post(
        CALCULATIONS,
        json=_stored_fields(household_id=str(uuid4()), variables=["not_a_variable"]),
    )

    assert response.status_code == 404
    assert simulation.submissions == []


@pytest.mark.parametrize("form", list(FORMS))
def test_an_empty_list_is_sent_as_given(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions)
    _, fields = FORMS[form]

    response = client.post(CALCULATIONS, json=fields(variables=[]))

    assert response.status_code == 202, response.json()
    (sent,) = simulation.submissions
    assert sent.model_dump().get("variables") == []


@pytest.mark.parametrize("form", list(FORMS))
def test_variables_are_sent_unchecked_when_the_running_version_has_no_catalog(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions, running_catalog=False)
    _, fields = FORMS[form]

    response = client.post(CALCULATIONS, json=fields(variables=["not_a_variable"]))

    assert response.status_code == 202, response.json()
    (sent,) = simulation.submissions
    assert sent.model_dump().get("variables") == ["not_a_variable"]


@pytest.mark.parametrize("form", list(FORMS))
def test_a_list_with_add_missing_variables_true_is_refused_and_not_sent(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions)
    _, fields = FORMS[form]

    response = client.post(
        CALCULATIONS, json=fields(add_missing_variables=True, variables=["snap"])
    )

    assert response.status_code == 422
    assert response.json() == INVALID_REQUEST
    assert simulation.submissions == []


@pytest.mark.parametrize("form", list(FORMS))
def test_a_variable_check_whose_catalog_cannot_be_queried_answers_503(
    client, sessions, simulation, form: str
) -> None:
    _store(sessions)
    # Only the variable check reads this table.
    with sessions.begin() as session:
        drop_tables(session, Variable)
    _, fields = FORMS[form]

    response = client.post(CALCULATIONS, json=fields(variables=["snap"]))

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "message": "V2 household calculation storage is unavailable",
    }
    assert simulation.submissions == []


def test_openapi_documents_the_list_and_its_refusal(client) -> None:
    schema = client.get("/v2/openapi.json").json()
    components = schema["components"]["schemas"]

    for form in ("HouseholdCalculationRequest", "InlineHouseholdCalculationRequest"):
        variables = components[form]["properties"].get("variables", {})
        (listed,) = [
            option for option in variables.get("anyOf", []) if "items" in option
        ] or [{}]
        assert listed.get("maxItems") == MAXIMUM_LISTED_VARIABLES, form
        assert "variables" not in components[form].get("required", [])
    submit = schema["paths"][CALCULATIONS]["post"]
    refusal = submit["responses"]["422"]
    refusal_schema = refusal["content"]["application/json"]["schema"]
    refusals = {option["$ref"].rsplit("/", 1)[-1] for option in refusal_schema["anyOf"]}
    assert "V2UnknownVariablesErrorResponse" in refusals
    assert "unknown_variables" in refusal["description"]
    unknown_variables = components.get("V2UnknownVariablesErrorResponse", {})
    assert set(unknown_variables.get("properties", ())) == {
        "status",
        "message",
        "code",
        "unknown_variables",
    }

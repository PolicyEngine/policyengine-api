"""Request extra calculations of a household report's run.

``POST /v2/reports/{report_id}/runs/{run_id}/household-calculations
?country_id=`` asks for more of a household report's run than it
calculated: the variables it lists, for each side's stored household as
entered or varied along axes. API v1 reads the report in its country and
checks it is a household report whose run hasn't failed, checks each
variable against the running catalog version, then asks the simulation
service, which finds each side's calculation of the same variables and axes
that hasn't failed, or creates and starts one. API v1 reads each back and
answers 201 with both, to follow with ``GET
/v2/household-run-calculations/{id}``. A failed run is refused with 409: run
the report again first.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from policyengine_api.data.v2.models import (
    HouseholdRunCalculation,
    ReportRunStatus,
    SimulationStatus,
)
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationAxis,
)
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationCountryError,
    HouseholdCalculationStorageError,
    HouseholdCalculationVariablesUnknownError,
)
from policyengine_api.services.v2.simulation_service.services import (
    SimulationSubmissionService,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceConflictError,
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.simulation_service.validators import (
    SubmissionStorageError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    ReportRunNotFoundError,
    StoredReportNotFoundError,
)
from tests.unit.v2.test_household_report_reads import (
    RunToStore,
    sessions,  # noqa: F401  # the fixture the service tests use
    store_economy_report,
    store_household_report,
)
from tests.unit.v2.test_household_report_submissions import (
    StoredHouseholds,
    unconfigured_client,
)
from tests.unit.v2.test_household_report_variables import RunningCatalogVariables
from tests.unit.v2.test_household_run_calculation_reads import (
    CALCULATION_ID,
    EARNINGS_VARIATION,
    VARIABLES,
    calculation_read,
    calculation_route_client,
)
from tests.unit.v2.test_simulation_submissions import (
    HOUSEHOLD_ONLY_UK,
    SERVED_COUNTRIES,
    StoredCountries,
    StoredDynamics,
    StoredPolicies,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.unit.v2.test_household_report_reads import StoredHouseholdReport

REPORT_ID = UUID("00000000-0000-0000-0000-00000000f001")
RUN_ID = UUID("00000000-0000-0000-0000-00000000f002")
REFORM_CALCULATION_ID = UUID("00000000-0000-0000-0000-00000000f003")
UNKNOWN_ID = UUID("00000000-0000-0000-0000-00000000f004")
CALCULATIONS = (
    f"/v2/reports/{REPORT_ID}/runs/{RUN_ID}/household-calculations?country_id=us"
)
CALCULATIONS_PATH = "/v2/reports/{report_id}/runs/{run_id}/household-calculations"
ONE_MEBIBYTE = 1024 * 1024


def _types() -> Any:
    # Imported here because the change these tests precede adds them.
    from policyengine_api.services.v2.household_run_calculations import types

    return types


def _validators() -> Any:
    # Imported here because the change these tests precede adds them.
    from policyengine_api.services.v2.household_run_calculations import validators

    return validators


def _calculations_input(**changes: Any) -> Any:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.simulation_service.types import (
        HouseholdRunCalculationsInput,
    )

    values: dict[str, Any] = {
        "country_id": "us",
        "report_id": REPORT_ID,
        "report_run_id": RUN_ID,
        "variables": tuple(VARIABLES),
        "axes": None,
    }
    return HouseholdRunCalculationsInput(**{**values, **changes})


def _created(baseline_id: UUID, reform_id: UUID | None) -> Any:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.simulation_service.types import (
        CreatedHouseholdRunCalculations,
    )

    return CreatedHouseholdRunCalculations(
        baseline_calculation_id=baseline_id, reform_calculation_id=reform_id
    )


def _insert_calculation(
    session: Session, *, simulation_run_id: UUID, simulation_id: UUID, axes: Any
) -> UUID:
    """Insert a pending extra calculation of the run, as the service inserts one."""
    calculation = HouseholdRunCalculation(
        simulation_run_id=simulation_run_id,
        simulation_id=simulation_id,
        variables=sorted(VARIABLES),
        axes=axes,
        key_version=1,
        calculation_key=hashlib.sha256(uuid4().bytes).hexdigest(),
        status=SimulationStatus.PENDING,
    )
    session.add(calculation)
    session.commit()
    return calculation.id


@dataclass
class CalculatingService:
    """The simulation service's client: inserts each side's calculation, recording it.

    It inserts a pending calculation of each side's simulation run of the
    stored report, as the simulation service does, and names them; with
    ``insert`` false it names calculations that don't exist, and with
    ``one_calculation`` it inserts the baseline's alone and names it on both
    sides, as for a report comparing a policy with itself. With ``error`` it
    raises that instead.
    """

    sessions: sessionmaker[Session]
    stored: StoredHouseholdReport
    insert: bool = True
    one_calculation: bool = False
    error: Exception | None = None
    requests: list[Any] = field(default_factory=list)

    def create_household_run_calculations(self, request: Any) -> Any:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if not self.insert:
            return _created(UNKNOWN_ID, None)
        axes = (
            None
            if request.axes is None
            else [
                [axis.model_dump(mode="json", exclude_unset=True) for axis in group]
                for group in request.axes
            ]
        )
        stored = self.stored
        assert stored.baseline_run_id is not None
        with self.sessions() as session:
            baseline_id = _insert_calculation(
                session,
                simulation_run_id=stored.baseline_run_id,
                simulation_id=stored.baseline_simulation_id,
                axes=axes,
            )
            if self.one_calculation:
                return _created(baseline_id, baseline_id)
            reform_id = None
            if stored.reform_run_id is not None:
                assert stored.reform_simulation_id is not None
                reform_id = _insert_calculation(
                    session,
                    simulation_run_id=stored.reform_run_id,
                    simulation_id=stored.reform_simulation_id,
                    axes=axes,
                )
        return _created(baseline_id, reform_id)


def _service(session_factory: sessionmaker[Session], submissions: Any) -> Any:
    # Imported here because the change these tests precede adds the submissions.
    from policyengine_api.services.v2.household_run_calculations.database_session import (  # noqa: E501  # a module path can't be split across lines
        HouseholdRunCalculationDatabaseSession,
    )
    from policyengine_api.services.v2.household_run_calculations.services import (
        V2HouseholdRunCalculationService,
    )

    return V2HouseholdRunCalculationService(
        HouseholdRunCalculationDatabaseSession(session_factory),
        submissions=submissions,
    )


def _store(
    session_factory: sessionmaker[Session],
    *,
    status: ReportRunStatus = ReportRunStatus.RUNNING,
    with_reform: bool = True,
) -> StoredHouseholdReport:
    with session_factory() as session:
        return store_household_report(
            session, with_reform=with_reform, run=RunToStore(status=status)
        )


def _create(service: Any, stored: StoredHouseholdReport, **changes: Any) -> Any:
    assert stored.report_run_id is not None
    arguments: dict[str, Any] = {
        "country_id": "us",
        "report_id": stored.report_id,
        "run_id": stored.report_run_id,
        "variables": VARIABLES,
        "axes": None,
        **changes,
    }
    return service.create_calculations(**arguments)


@pytest.mark.parametrize(
    "status",
    [ReportRunStatus.PENDING, ReportRunStatus.RUNNING, ReportRunStatus.SUCCEEDED],
)
def test_each_sides_calculation_is_created_then_read(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    status: ReportRunStatus,
) -> None:
    stored = _store(sessions, status=status)
    calculating = CalculatingService(sessions, stored)

    created = _create(_service(sessions, calculating), stored)

    assert created.baseline.status == "pending"
    assert created.baseline.variables == tuple(sorted(VARIABLES))
    assert created.baseline.axes is None
    assert created.baseline.result is None
    assert created.reform is not None
    assert created.reform.id != created.baseline.id
    assert created.reform.status == "pending"


def test_the_simulation_service_is_asked_for_the_runs_variables_and_axes(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)
    calculating = CalculatingService(sessions, stored)
    axes = [[HouseholdCalculationAxis(**EARNINGS_VARIATION[0][0])]]

    created = _create(_service(sessions, calculating), stored, axes=axes)

    assert calculating.requests == [
        _calculations_input(
            report_id=stored.report_id,
            report_run_id=stored.report_run_id,
            axes=axes,
        )
    ]
    assert created.baseline.axes == EARNINGS_VARIATION


def test_a_report_of_the_baseline_alone_has_no_reform_calculation(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions, with_reform=False)

    created = _create(_service(sessions, CalculatingService(sessions, stored)), stored)

    assert created.reform is None


def test_one_calculation_named_on_both_sides_is_read_for_both(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)
    calculating = CalculatingService(sessions, stored, one_calculation=True)

    created = _create(_service(sessions, calculating), stored)

    assert created.reform == created.baseline


def test_a_failed_run_is_refused_before_the_simulation_service_is_asked(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions, status=ReportRunStatus.FAILED)
    calculating = CalculatingService(sessions, stored)

    with pytest.raises(_validators().ReportRunFailedError) as refused:
        _create(_service(sessions, calculating), stored)

    assert str(refused.value) == (
        f"Report run {stored.report_run_id} failed. Run the report again, then "
        "request the calculations of its new run."
    )
    assert calculating.requests == []


@pytest.mark.parametrize(
    ("changes", "error_type"),
    [
        ({"report_id": UNKNOWN_ID}, StoredReportNotFoundError),
        ({"country_id": "uk"}, StoredReportNotFoundError),
        ({"run_id": UNKNOWN_ID}, ReportRunNotFoundError),
    ],
    ids=["unknown report", "report of another country", "unknown run"],
)
def test_an_unknown_report_or_run_is_not_found(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
    changes: dict[str, Any],
    error_type: type[Exception],
) -> None:
    stored = _store(sessions)
    calculating = CalculatingService(sessions, stored)

    with pytest.raises(error_type):
        _create(_service(sessions, calculating), stored, **changes)

    assert calculating.requests == []


def test_a_run_of_another_report_is_not_found(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)
    with sessions() as session:
        other = store_household_report(
            session, country="uk", run=RunToStore(status=ReportRunStatus.RUNNING)
        )
    calculating = CalculatingService(sessions, stored)

    with pytest.raises(ReportRunNotFoundError):
        _create(_service(sessions, calculating), stored, run_id=other.report_run_id)

    assert calculating.requests == []


def test_an_economy_report_has_no_extra_calculations(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)
    with sessions() as session:
        economy_report_id = store_economy_report(session)
    calculating = CalculatingService(sessions, stored)

    with pytest.raises(_validators().HouseholdCalculationsNotAvailableError) as refused:
        _create(_service(sessions, calculating), stored, report_id=economy_report_id)

    assert str(refused.value) == (
        "Only a household report's runs have extra calculations; report "
        f"{economy_report_id} is not a household report."
    )
    assert calculating.requests == []


def test_calculations_that_cannot_be_read_back_are_named(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)
    calculating = CalculatingService(sessions, stored, insert=False)

    with pytest.raises(_validators().HouseholdRunCalculationsUnreadableError) as failed:
        _create(_service(sessions, calculating), stored)

    assert failed.value.baseline_calculation_id == UNKNOWN_ID
    assert failed.value.reform_calculation_id is None
    assert failed.value.country_id == "us"


def test_without_the_simulation_service_nothing_is_created(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    stored = _store(sessions)

    with pytest.raises(SimulationServiceUnavailableError):
        _create(_service(sessions, None), stored)


@dataclass
class RecordingCalculations:
    """The simulation service's client, recording each request it is sent."""

    requests: list[Any] = field(default_factory=list)

    def create_household_run_calculations(self, request: Any) -> Any:
        self.requests.append(request)
        return _created(CALCULATION_ID, REFORM_CALCULATION_ID)


def _submissions(
    client_factory: Any,
    variables: RunningCatalogVariables,
    *,
    countries: StoredCountries | None = None,
) -> SimulationSubmissionService:
    return SimulationSubmissionService(
        countries=countries or StoredCountries(countries=SERVED_COUNTRIES),
        households=StoredHouseholds(),
        policies=StoredPolicies(),
        dynamics=StoredDynamics(),
        variables=variables,
        client_factory=client_factory,
    )


def test_the_variables_are_checked_then_sent() -> None:
    client = RecordingCalculations()
    variables = RunningCatalogVariables(known=frozenset(VARIABLES))
    request = _calculations_input()

    created = _submissions(lambda: client, variables).create_household_run_calculations(
        request
    )

    assert variables.checked == [("us", tuple(VARIABLES))]
    assert client.requests == [request]
    assert created == _created(CALCULATION_ID, REFORM_CALCULATION_ID)


def test_unknown_variables_are_refused_by_name_unsent() -> None:
    variables = RunningCatalogVariables(known=frozenset(VARIABLES))

    with pytest.raises(HouseholdCalculationVariablesUnknownError) as refused:
        _submissions(unconfigured_client, variables).create_household_run_calculations(
            _calculations_input(variables=(*VARIABLES, "snep"))
        )

    assert refused.value.unknown_variables == ("snep",)


def test_a_country_without_household_calculations_is_refused_unsent() -> None:
    countries = StoredCountries(
        countries=[country for country in HOUSEHOLD_ONLY_UK if country.id != "us"]
    )

    with pytest.raises(HouseholdCalculationCountryError):
        _submissions(
            unconfigured_client, RunningCatalogVariables(), countries=countries
        ).create_household_run_calculations(_calculations_input())


def test_a_variable_check_that_cannot_read_storage_is_a_storage_failure() -> None:
    variables = RunningCatalogVariables(
        error=HouseholdCalculationStorageError("catalog unavailable")
    )

    with pytest.raises(SubmissionStorageError):
        _submissions(unconfigured_client, variables).create_household_run_calculations(
            _calculations_input()
        )


@dataclass
class FakeCalculationCreates:
    """Answer each request with ``created`` or raise ``error``, recording it."""

    created: Any = None
    error: Exception | None = None
    requests: list[dict[str, Any]] = field(default_factory=list)

    def create_calculations(self, **arguments: Any) -> Any:
        self.requests.append(arguments)
        if self.error is not None:
            raise self.error
        return self.created


def _created_reads(*, with_reform: bool = True) -> Any:
    return _types().HouseholdRunCalculationsRead(
        baseline=calculation_read(status="pending", result=None, completed_at=None),
        reform=(
            calculation_read(
                id=REFORM_CALCULATION_ID,
                status="pending",
                result=None,
                completed_at=None,
            )
            if with_reform
            else None
        ),
    )


def _item(calculation_id: UUID) -> dict[str, Any]:
    return {
        "id": str(calculation_id),
        "status": "pending",
        "variables": VARIABLES,
        "axes": EARNINGS_VARIATION,
        "result": None,
        "error_message": None,
        "created_at": "2026-12-04T09:00:00Z",
        "completed_at": None,
    }


def test_requesting_calculations_answers_201_with_each_side() -> None:
    service = FakeCalculationCreates(created=_created_reads())

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": VARIABLES, "axes": EARNINGS_VARIATION}
    )

    assert response.status_code == 201, response.text
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "baseline": _item(CALCULATION_ID),
            "reform": _item(REFORM_CALCULATION_ID),
        },
    }
    (request,) = service.requests
    assert request == {
        "country_id": "us",
        "report_id": REPORT_ID,
        "run_id": RUN_ID,
        "variables": VARIABLES,
        "axes": [[HouseholdCalculationAxis(**EARNINGS_VARIATION[0][0])]],
    }


def test_a_report_of_the_baseline_alone_answers_a_null_reform() -> None:
    service = FakeCalculationCreates(created=_created_reads(with_reform=False))

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": VARIABLES}
    )

    assert response.status_code == 201, response.text
    assert response.json()["result"]["reform"] is None
    assert service.requests[0]["axes"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"variables": []},
        {"variables": ["snap", "snap"]},
        {"variables": ["snap"], "add_missing_variables": True},
        {
            "variables": ["snap"],
            "axes": [
                [
                    {"name": "employment_income", "count": 2, "min": 0, "max": 1},
                    {"name": "age", "count": 3, "min": 20, "max": 60},
                ]
            ],
        },
        {
            "variables": ["snap"],
            "axes": [
                [{"name": "employment_income", "count": 101, "min": 0, "max": 1}],
                [{"name": "age", "count": 100, "min": 20, "max": 60}],
            ],
        },
    ],
    ids=[
        "no variables",
        "an empty list",
        "a variable listed twice",
        "a field the route doesn't take",
        "a group of uneven point counts",
        "a grid of too many points",
    ],
)
def test_a_body_the_route_cannot_take_is_refused_unsent(body: dict[str, Any]) -> None:
    service = FakeCalculationCreates(created=_created_reads())

    response = calculation_route_client(service).post(CALCULATIONS, json=body)

    assert response.status_code == 422, response.text
    assert service.requests == []


def test_a_body_over_1_mib_is_refused() -> None:
    service = FakeCalculationCreates(created=_created_reads())
    padding = "x" * ONE_MEBIBYTE

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": [padding]}
    )

    assert response.status_code == 413
    assert service.requests == []


def test_a_request_naming_no_country_is_refused() -> None:
    service = FakeCalculationCreates(created=_created_reads())

    response = calculation_route_client(service).post(
        CALCULATIONS.split("?", 1)[0], json={"variables": VARIABLES}
    )

    assert response.status_code == 422
    assert service.requests == []


def _refusal(name: str) -> Exception:
    """Return the error the service raises for the refusal ``name``."""
    errors: dict[str, Any] = {
        "unknown report": lambda: StoredReportNotFoundError("Report not found"),
        "unknown run": lambda: ReportRunNotFoundError("Run not found"),
        "not a household report": lambda: (
            _validators().HouseholdCalculationsNotAvailableError("Not a household")
        ),
        "failed run": lambda: _validators().ReportRunFailedError("The run failed"),
        "the service's conflict": lambda: SimulationServiceConflictError("Not now"),
        "the service's refusal": lambda: SimulationServiceInvalidRequestError("No"),
        "no household calculations": lambda: HouseholdCalculationCountryError("No"),
        "the service unavailable": lambda: SimulationServiceUnavailableError("Down"),
        "the service failed": lambda: SimulationServiceInternalError("Failed"),
        "storage": lambda: _validators().HouseholdRunCalculationStorageError("x"),
        "submission storage": lambda: SubmissionStorageError("x"),
    }
    return errors[name]()


@pytest.mark.parametrize(
    ("refusal", "status_code"),
    [
        ("unknown report", 404),
        ("unknown run", 404),
        ("not a household report", 422),
        ("failed run", 409),
        ("the service's conflict", 409),
        ("the service's refusal", 422),
        ("no household calculations", 422),
        ("the service unavailable", 503),
        ("the service failed", 502),
        ("storage", 503),
        ("submission storage", 503),
    ],
)
def test_each_refusal_answers_its_status(refusal: str, status_code: int) -> None:
    service = FakeCalculationCreates(error=_refusal(refusal))

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": VARIABLES}
    )

    assert response.status_code == status_code, response.text
    assert response.json()["status"] == "error"


def test_unknown_variables_answer_422_naming_them() -> None:
    service = FakeCalculationCreates(
        error=HouseholdCalculationVariablesUnknownError(("snep",))
    )

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": ["snep"]}
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "unknown_variables"
    assert body["unknown_variables"] == ["snep"]


def test_calculations_that_cannot_be_read_back_answer_502_naming_them() -> None:
    service = FakeCalculationCreates(
        error=_validators().HouseholdRunCalculationsUnreadableError(
            country_id="us",
            report_id=REPORT_ID,
            run_id=RUN_ID,
            baseline_calculation_id=CALCULATION_ID,
            reform_calculation_id=REFORM_CALCULATION_ID,
        )
    )

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": VARIABLES}
    )

    assert response.status_code == 502
    assert response.json() == {
        "status": "error",
        "message": (
            "The simulation service created the extra calculations of report "
            f"{REPORT_ID}'s run {RUN_ID}, but they could not be read back. Read "
            f"them with GET /v2/household-run-calculations/{CALCULATION_ID}"
            "?country_id=us and GET /v2/household-run-calculations/"
            f"{REFORM_CALCULATION_ID}?country_id=us rather than requesting them "
            "again."
        ),
        "baseline_calculation_id": str(CALCULATION_ID),
        "reform_calculation_id": str(REFORM_CALCULATION_ID),
    }


def test_one_calculation_that_cannot_be_read_back_is_named_once() -> None:
    service = FakeCalculationCreates(
        error=_validators().HouseholdRunCalculationsUnreadableError(
            country_id="us",
            report_id=REPORT_ID,
            run_id=RUN_ID,
            baseline_calculation_id=CALCULATION_ID,
            reform_calculation_id=CALCULATION_ID,
        )
    )

    response = calculation_route_client(service).post(
        CALCULATIONS, json={"variables": VARIABLES}
    )

    assert response.status_code == 502
    assert response.json()["message"] == (
        "The simulation service created the extra calculations of report "
        f"{REPORT_ID}'s run {RUN_ID}, but they could not be read back. Read "
        f"them with GET /v2/household-run-calculations/{CALCULATION_ID}"
        "?country_id=us rather than requesting them again."
    )


def test_the_openapi_document_describes_the_request() -> None:
    document = calculation_route_client().get("/v2/openapi.json").json()
    schemas = document["components"]["schemas"]

    create = document["paths"][CALCULATIONS_PATH]["post"]
    assert {"201", "404", "409", "413", "422", "502", "503"} <= set(create["responses"])
    success = create["responses"]["201"]["content"]["application/json"]["schema"]
    result_name = success["$ref"].rsplit("/", 1)[-1]
    assert result_name == "HouseholdRunCalculationsCreatedResponse"
    body = create["requestBody"]["content"]["application/json"]["schema"]
    request = schemas[body["$ref"].rsplit("/", 1)[-1]]
    assert request["required"] == ["variables"]
    assert request["properties"]["variables"]["minItems"] == 1
    assert set(request["properties"]) == {"variables", "axes"}
    assert request["additionalProperties"] is False

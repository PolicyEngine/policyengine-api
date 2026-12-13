"""Read an extra calculation of a household report's run.

A household report's other views ask for more than its run calculated, such
as ``marginal_tax_rate`` or an earnings variation: each is an extra
calculation of one side's simulation run, a row of
``household_run_calculations``, which the simulation service inserts and its
household function completes. ``GET
/v2/household-run-calculations/{calculation_id}?country_id=`` reads one, for
following it until it finishes: its status, the variables and axes it
calculates, the calculated household once it has succeeded, and the error
message once it has failed. A calculation of another country's run is not
found. The read never calls the simulation service.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from flask import Flask

from policyengine_api.asgi_factory import create_asgi_app
from policyengine_api.data.v2.models import (
    HouseholdRunCalculation,
    SimulationStatus,
)
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.migration_flags import (
    RouteImplementation,
    RouteImplementationSettings,
)
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationOutput,
)
from tests.unit.v2.test_household_report_reads import (
    sessions,  # noqa: F401  # the fixture the service tests use
    store_household_report,
    succeeded_document,
    succeeded_run,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.unit.v2.test_household_report_reads import StoredHouseholdReport

CALCULATION_ID = UUID("00000000-0000-0000-0000-00000000c001")
STARTED_AT = datetime(2026, 12, 4, 9, tzinfo=UTC)
COMPLETED_AT = STARTED_AT + timedelta(seconds=40)
VARIABLES = ["employment_income", "household_net_income", "marginal_tax_rate"]
EARNINGS_VARIATION = [
    [{"name": "employment_income", "count": 401, "min": 0, "max": 200_000}]
]
CALCULATED_HOUSEHOLD = {
    "people": {"you": {"marginal_tax_rate": {"2026": [0.0, 0.153, 0.3]}}}
}
FAILURE_MESSAGE = "calculation_failed: The household function raised"
PATH = f"/v2/household-run-calculations/{CALCULATION_ID}?country_id=us"


def _store_calculation(  # noqa: PLR0913  # the session and report, then each column a test varies
    session: Session,
    stored: StoredHouseholdReport,
    *,
    status: SimulationStatus = SimulationStatus.PENDING,
    result: dict[str, Any] | None = None,
    error_message: str | None = None,
    axes: list[Any] | None = None,
) -> UUID:
    """Store an extra calculation of the baseline's run, as the service stores one."""
    assert stored.baseline_run_id is not None
    finished = status in {SimulationStatus.SUCCEEDED, SimulationStatus.FAILED}
    calculation = HouseholdRunCalculation(
        simulation_run_id=stored.baseline_run_id,
        simulation_id=stored.baseline_simulation_id,
        variables=VARIABLES,
        axes=axes,
        key_version=1,
        calculation_key=hashlib.sha256(uuid4().bytes).hexdigest(),
        status=status,
        modal_call_id="fc-extra-calculation",
        error_message=error_message,
        result=result,
        started_at=None if status is SimulationStatus.PENDING else STARTED_AT,
        completed_at=COMPLETED_AT if finished else None,
    )
    session.add(calculation)
    session.commit()
    return calculation.id


def _service(session_factory: sessionmaker[Session]) -> Any:
    # Imported here because the change these tests precede adds them.
    from policyengine_api.services.v2.household_run_calculations.database_session import (  # noqa: E501  # a module path can't be split across lines
        HouseholdRunCalculationDatabaseSession,
    )
    from policyengine_api.services.v2.household_run_calculations.services import (
        V2HouseholdRunCalculationService,
    )

    return V2HouseholdRunCalculationService(
        HouseholdRunCalculationDatabaseSession(session_factory)
    )


def _validators() -> Any:
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.household_run_calculations import validators

    return validators


def test_a_pending_calculation_reads_what_it_calculates_and_no_result(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        calculation_id = _store_calculation(session, stored, axes=EARNINGS_VARIATION)

    read = _service(sessions).get_calculation(
        country_id="us", calculation_id=calculation_id
    )

    assert read.id == calculation_id
    assert read.status == "pending"
    assert read.variables == tuple(VARIABLES)
    assert read.axes == EARNINGS_VARIATION
    assert read.result is None
    assert read.error_message is None
    assert read.completed_at is None


def test_a_succeeded_calculation_reads_its_calculated_household(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        calculation_id = _store_calculation(
            session,
            stored,
            status=SimulationStatus.SUCCEEDED,
            result=succeeded_document(
                CALCULATED_HOUSEHOLD,
                warnings=["ignored_input"],
                spm_config={"geography_kind": "national"},
                spm_provenance={"scenario": "baseline"},
            ),
        )

    read = _service(sessions).get_calculation(
        country_id="us", calculation_id=calculation_id
    )

    assert read.status == "succeeded"
    assert read.axes is None
    assert read.result == HouseholdCalculationOutput(
        household=CALCULATED_HOUSEHOLD,
        warnings=("ignored_input",),
        spm_config={"geography_kind": "national"},
        spm_provenance={"scenario": "baseline"},
    )
    assert read.error_message is None
    assert read.completed_at is not None


def test_a_failed_calculation_reads_its_error_message(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        calculation_id = _store_calculation(
            session,
            stored,
            status=SimulationStatus.FAILED,
            error_message=FAILURE_MESSAGE,
        )

    read = _service(sessions).get_calculation(
        country_id="us", calculation_id=calculation_id
    )

    assert read.status == "failed"
    assert read.result is None
    assert read.error_message == FAILURE_MESSAGE


def test_an_unknown_calculation_is_not_found(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with pytest.raises(_validators().HouseholdRunCalculationNotFoundError):
        _service(sessions).get_calculation(
            country_id="us", calculation_id=CALCULATION_ID
        )


def test_a_calculation_of_another_countrys_run_is_not_found(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, country="uk", run=succeeded_run())
        calculation_id = _store_calculation(session, stored)

    with pytest.raises(_validators().HouseholdRunCalculationNotFoundError):
        _service(sessions).get_calculation(
            country_id="us", calculation_id=calculation_id
        )


def test_a_succeeded_calculation_whose_result_cannot_be_read_is_unreadable(
    sessions: sessionmaker[Session],  # noqa: F811  # the fixture imported above
) -> None:
    with sessions() as session:
        stored = store_household_report(session, run=succeeded_run())
        calculation_id = _store_calculation(
            session,
            stored,
            status=SimulationStatus.SUCCEEDED,
            result={"status": "succeeded", "schema_version": 1},
        )

    with pytest.raises(_validators().HouseholdRunCalculationResultUnreadableError):
        _service(sessions).get_calculation(
            country_id="us", calculation_id=calculation_id
        )


def calculation_read(**changes: Any) -> Any:
    """Return the service's read of a succeeded extra calculation of a variation."""
    # Imported here because the change these tests precede adds it.
    from policyengine_api.services.v2.household_run_calculations.types import (
        HouseholdRunCalculationRead,
    )

    fields: dict[str, Any] = {
        "id": CALCULATION_ID,
        "status": "succeeded",
        "variables": tuple(VARIABLES),
        "axes": EARNINGS_VARIATION,
        "result": HouseholdCalculationOutput(
            household=CALCULATED_HOUSEHOLD,
            warnings=(),
            spm_config=None,
            spm_provenance=None,
        ),
        "error_message": None,
        "created_at": STARTED_AT,
        "completed_at": COMPLETED_AT,
        **changes,
    }
    return HouseholdRunCalculationRead(**fields)


@dataclass
class FakeCalculationService:
    """Answer with ``calculation`` or raise ``error``, recording each read."""

    calculation: Any = None
    error: Exception | None = None
    reads: list[tuple[str, UUID]] = field(default_factory=list)

    def get_calculation(self, *, country_id: str, calculation_id: UUID) -> Any:
        self.reads.append((country_id, calculation_id))
        if self.error is not None:
            raise self.error
        return self.calculation


def calculation_route_client(service: FakeCalculationService | None = None) -> Any:
    """Serve the routes, with ``service`` reading extra calculations."""
    factories: dict[str, Any] = {}
    if service is not None:
        factories["v2_household_run_calculation_service_factory"] = lambda: service
    dependencies = NativeRouteDependencies(
        readiness_probe=lambda: True,
        gateway_client_factory=lambda: None,
        metadata_reader_factory=lambda: None,
        **factories,
    )
    settings = RouteImplementationSettings(
        health=RouteImplementation.FLASK_FALLBACK,
        specification=RouteImplementation.FLASK_FALLBACK,
        metadata=RouteImplementation.FLASK_FALLBACK,
    )
    return TestClient(
        create_asgi_app(
            Flask(__name__), dependencies=dependencies, route_settings=settings
        )
    )


def test_reading_a_calculation_answers_it_with_its_result() -> None:
    service = FakeCalculationService(calculation=calculation_read())

    response = calculation_route_client(service).get(PATH)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "ok",
        "message": None,
        "result": {
            "item": {
                "id": str(CALCULATION_ID),
                "status": "succeeded",
                "variables": VARIABLES,
                "axes": EARNINGS_VARIATION,
                "result": {
                    "household": CALCULATED_HOUSEHOLD,
                    "warnings": [],
                    "spm_config": None,
                    "spm_provenance": None,
                },
                "error_message": None,
                "created_at": "2026-12-04T09:00:00Z",
                "completed_at": "2026-12-04T09:00:40Z",
            }
        },
    }
    assert service.reads == [("us", CALCULATION_ID)]


def test_reading_a_failed_calculation_answers_its_error_message() -> None:
    service = FakeCalculationService(
        calculation=calculation_read(
            status="failed", result=None, error_message=FAILURE_MESSAGE
        )
    )

    response = calculation_route_client(service).get(PATH)

    assert response.status_code == 200, response.text
    item = response.json()["result"]["item"]
    assert (item["status"], item["result"], item["error_message"]) == (
        "failed",
        None,
        FAILURE_MESSAGE,
    )


def test_reading_an_unknown_calculation_answers_404() -> None:
    errors = _validators()
    service = FakeCalculationService(
        error=errors.HouseholdRunCalculationNotFoundError(
            f"Household run calculation {CALCULATION_ID} not found."
        )
    )

    response = calculation_route_client(service).get(PATH)

    assert response.status_code == 404
    assert response.json() == {
        "status": "error",
        "message": f"Household run calculation {CALCULATION_ID} not found.",
    }


@pytest.mark.parametrize(
    ("error_name", "status_code"),
    [
        ("HouseholdRunCalculationStorageError", 503),
        ("HouseholdRunCalculationResultUnreadableError", 500),
    ],
    ids=["storage", "unreadable"],
)
def test_a_read_that_fails_answers_its_status(
    error_name: str, status_code: int
) -> None:
    error = getattr(_validators(), error_name)("an internal detail")
    service = FakeCalculationService(error=error)

    response = calculation_route_client(service).get(PATH)

    assert response.status_code == status_code
    assert response.json()["status"] == "error"
    assert "an internal detail" not in response.json()["message"]


def test_a_read_naming_no_country_is_refused() -> None:
    service = FakeCalculationService(calculation=calculation_read())

    response = calculation_route_client(service).get(
        f"/v2/household-run-calculations/{CALCULATION_ID}"
    )

    assert response.status_code == 422
    assert service.reads == []


def test_the_openapi_document_describes_the_read() -> None:
    document = calculation_route_client().get("/v2/openapi.json").json()
    schemas = document["components"]["schemas"]

    read = document["paths"]["/v2/household-run-calculations/{calculation_id}"]["get"]
    assert {"200", "404", "422", "500", "503"} <= set(read["responses"])
    success = read["responses"]["200"]["content"]["application/json"]["schema"]
    assert success["$ref"].rsplit("/", 1)[-1] == "HouseholdRunCalculationResponse"
    item = schemas["HouseholdRunCalculationItem"]
    assert set(item["required"]) == {
        "id",
        "status",
        "variables",
        "axes",
        "result",
        "error_message",
        "created_at",
        "completed_at",
    }

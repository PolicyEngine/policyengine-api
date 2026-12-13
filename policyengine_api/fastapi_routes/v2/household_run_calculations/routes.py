"""Native FastAPI routes requesting and reading extra calculations of household runs.

An extra calculation calculates more of one side of a household report's
run, such as ``marginal_tax_rate`` or an earnings variation. The simulation
service inserts it in ``household_run_calculations`` and its household
function completes it; reading one reads the row and never calls the
simulation service. Requesting them checks the report, its run and the
variables listed, then asks the simulation service for each side's
calculation, which it finds or creates and starts. No account is needed,
as for reading or running a report; nothing is recorded for a user.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import (
    _default_v2_household_run_calculation_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorMapping,
    run_v2_operation,
)
from policyengine_api.fastapi_routes.v2.household_run_calculations.request_models import (  # noqa: E501  # a module path can't be split across lines
    HouseholdRunCalculationsRequest,
)
from policyengine_api.fastapi_routes.v2.household_run_calculations.response_models import (  # noqa: E501  # a module path can't be split across lines
    HOUSEHOLD_RUN_CALCULATION_READ_RESPONSES,
    HOUSEHOLD_RUN_CALCULATIONS_CREATE_RESPONSES,
    HouseholdRunCalculationItem,
    HouseholdRunCalculationResponse,
    HouseholdRunCalculationResult,
    HouseholdRunCalculationsCreatedResponse,
    HouseholdRunCalculationsCreatedResult,
    HouseholdRunCalculationsUnreadableResponse,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    SUBMISSION_ERROR_MAPPINGS,
    SUBMISSION_REFUSALS,
    created_record_unreadable_answer,
    simulation_resource_operation,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    request_size_limit,
)
from policyengine_api.query_parameters import HouseholdRunCalculationQuery
from policyengine_api.services.v2.household_run_calculations.validators import (
    HouseholdCalculationsNotAvailableError,
    HouseholdRunCalculationNotFoundError,
    HouseholdRunCalculationResultUnreadableError,
    HouseholdRunCalculationStorageError,
    HouseholdRunCalculationsUnreadableError,
    ReportRunFailedError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceConflictError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    ReportRunNotFoundError,
    StoredReportNotFoundError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_api.fastapi_routes.dependencies import (
        NativeRouteDependencies,
        V2HouseholdRunCalculationResourceService,
    )

HouseholdRunCalculationQueryDependency = Annotated[
    HouseholdRunCalculationQuery,
    Depends(query_dependency(HouseholdRunCalculationQuery)),
]
# A list of 10,000 variable names of 60 characters is about 615 KiB of JSON,
# within the limit, as for a household report's list.
MAXIMUM_CALCULATIONS_REQUEST_BYTES = 1024 * 1024
enforce_calculations_request_size = request_size_limit(
    MAXIMUM_CALCULATIONS_REQUEST_BYTES, label="1 MiB"
)
HOUSEHOLD_RUN_CALCULATION_ERROR_MAPPINGS = (
    V2ErrorMapping((HouseholdRunCalculationNotFoundError,), 404),
    V2ErrorMapping(
        (HouseholdRunCalculationResultUnreadableError,),
        500,
        "Stored household run calculation result is unreadable",
    ),
    V2ErrorMapping(
        (HouseholdRunCalculationStorageError, V2ConfigurationError),
        503,
        "V2 household run calculation storage is unavailable",
    ),
)


# Refusals a caller can act on carry their own message and are not logged.
HOUSEHOLD_RUN_CALCULATIONS_CREATE_REFUSALS: tuple[type[Exception], ...] = (
    StoredReportNotFoundError,
    ReportRunNotFoundError,
    HouseholdCalculationsNotAvailableError,
    ReportRunFailedError,
    SimulationServiceConflictError,
    *SUBMISSION_REFUSALS,
)
HOUSEHOLD_RUN_CALCULATIONS_CREATE_ERROR_MAPPINGS = (
    V2ErrorMapping((StoredReportNotFoundError, ReportRunNotFoundError), 404),
    V2ErrorMapping((ReportRunFailedError, SimulationServiceConflictError), 409),
    V2ErrorMapping((HouseholdCalculationsNotAvailableError,), 422),
    *SUBMISSION_ERROR_MAPPINGS,
    V2ErrorMapping(
        (HouseholdRunCalculationStorageError,),
        503,
        "V2 household run calculation storage is unavailable",
    ),
)


def _unreadable_message(error: HouseholdRunCalculationsUnreadableError) -> str:
    """Say where to read the calculations the simulation service named.

    A report comparing a policy with itself names one calculation on both
    sides, so its read is named once.
    """
    calculation_ids = dict.fromkeys(
        calculation_id
        for calculation_id in (
            error.baseline_calculation_id,
            error.reform_calculation_id,
        )
        if calculation_id is not None
    )
    reads = " and ".join(
        f"GET /v2/household-run-calculations/{calculation_id}"
        f"?country_id={error.country_id}"
        for calculation_id in calculation_ids
    )
    return (
        "The simulation service created the extra calculations of report "
        f"{error.report_id}'s run {error.run_id}, but they could not be read "
        f"back. Read them with {reads} rather than requesting them again."
    )


def _create_calculations(
    service: V2HouseholdRunCalculationResourceService,
    *,
    country_id: str,
    report_id: UUID,
    run_id: UUID,
    body: HouseholdRunCalculationsRequest,
) -> HouseholdRunCalculationsCreatedResponse | JSONResponse:
    """Request the calculations ``body`` lists; answer each side's.

    Calculations that cannot be read back once the simulation service named
    them answer 502, naming each. Every other failure is raised, for the
    route's error mappings to answer.
    """
    try:
        created = service.create_calculations(
            country_id=country_id,
            report_id=report_id,
            run_id=run_id,
            variables=body.variables,
            axes=body.axes,
        )
    except HouseholdRunCalculationsUnreadableError as error:
        return created_record_unreadable_answer(
            "v2_household_run_calculations_unreadable",
            error,
            HouseholdRunCalculationsUnreadableResponse(
                message=_unreadable_message(error),
                baseline_calculation_id=error.baseline_calculation_id,
                reform_calculation_id=error.reform_calculation_id,
            ),
        )
    return HouseholdRunCalculationsCreatedResponse(
        result=HouseholdRunCalculationsCreatedResult(
            baseline=HouseholdRunCalculationItem.from_read(created.baseline),
            reform=(
                None
                if created.reform is None
                else HouseholdRunCalculationItem.from_read(created.reform)
            ),
        )
    )


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2HouseholdRunCalculationResourceService]:
    if dependencies.v2_household_run_calculation_service_factory is not None:
        return dependencies.v2_household_run_calculation_service_factory
    return _default_v2_household_run_calculation_service_factory


def build_v2_household_run_calculation_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the extra calculation routes without opening any connection."""
    router = APIRouter(prefix="/v2")
    service_factory = _service_factory(dependencies)

    @router.post(
        "/reports/{report_id}/runs/{run_id}/household-calculations",
        response_model=HouseholdRunCalculationsCreatedResponse,
        status_code=201,
        responses=HOUSEHOLD_RUN_CALCULATIONS_CREATE_RESPONSES,
        summary="Request extra calculations of a household report's run",
        description=(
            "Calculates more of each side of a household report's run than the "
            "run did: the variables listed, for the side's stored household as "
            "entered, or varied along axes, under the side's policy, dynamic and "
            "year, on the run's versions. Checks that the report is a household "
            "report of the country, that the run is one of its own and hasn't "
            "failed (a failed run answers 409: run the report again first), and "
            "that each variable is a variable of the running catalog version, "
            "then has the simulation service find, for each side, the "
            "calculation of the same variables and axes that hasn't failed, or "
            "create and start one. A pending, running or succeeded run may be "
            "calculated; one on other versions than the simulation service's "
            "default worker's answers 409. Answers 201 with each side's "
            "calculation, found or created (reform null for a report of the "
            "baseline alone); read each with GET "
            "/v2/household-run-calculations/{id} until it has succeeded or "
            "failed. No user credential is needed, and nothing is recorded "
            "for a user."
        ),
    )
    def create_household_run_calculations(
        report_id: UUID,
        run_id: UUID,
        body: HouseholdRunCalculationsRequest,
        query: HouseholdRunCalculationQueryDependency,
        _size: Annotated[None, Depends(enforce_calculations_request_size)],
    ) -> HouseholdRunCalculationsCreatedResponse | JSONResponse:
        def create() -> HouseholdRunCalculationsCreatedResponse | JSONResponse:
            return _create_calculations(
                service_factory(),
                country_id=query.country_id,
                report_id=report_id,
                run_id=run_id,
                body=body,
            )

        return simulation_resource_operation(
            create,
            HOUSEHOLD_RUN_CALCULATIONS_CREATE_ERROR_MAPPINGS,
            refusals=HOUSEHOLD_RUN_CALCULATIONS_CREATE_REFUSALS,
            event="v2_household_run_calculations_failed",
            fallback_message="V2 household run calculation request failed",
        )

    @router.get(
        "/household-run-calculations/{calculation_id}",
        response_model=HouseholdRunCalculationResponse,
        responses=HOUSEHOLD_RUN_CALCULATION_READ_RESPONSES,
        summary="Read an extra calculation of a household report's run",
        description=(
            "Reads one extra calculation of a side of a household report's run, "
            "for following it until it finishes: its status, the variables and "
            "axes it calculates, the calculated household once it has succeeded "
            "and the error message once it has failed. A calculation of another "
            "country's run is not found. Never calls the simulation service."
        ),
    )
    def get_household_run_calculation(
        calculation_id: UUID,
        query: HouseholdRunCalculationQueryDependency,
    ) -> HouseholdRunCalculationResponse | JSONResponse:
        def read() -> HouseholdRunCalculationResponse:
            calculation = service_factory().get_calculation(
                country_id=query.country_id, calculation_id=calculation_id
            )
            return HouseholdRunCalculationResponse(
                result=HouseholdRunCalculationResult(
                    item=HouseholdRunCalculationItem.from_read(calculation)
                )
            )

        return run_v2_operation(
            read,
            HOUSEHOLD_RUN_CALCULATION_ERROR_MAPPINGS,
            fallback_message="V2 household run calculation read failed",
        )

    return router

"""Native FastAPI routes calculating households, and reading the results.

The calculation runs on the simulation service, which records it as a job in
``household_jobs``; the routes need no account. Submitting sends the
simulation service the stored household's, policy's and dynamic's IDs, or a
household given in the request with its parameter values and year, once
API v1's own checks pass; a household given in the request is not stored.
Reading reads the job from the database and never calls the simulation
service.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar
from uuid import UUID

from fastapi import APIRouter, Response
from starlette.responses import JSONResponse

from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import (
    _default_v2_household_calculation_service_factory,
)
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorMapping,
    run_v2_operation,
    v2_missing_parameters_response,
    v2_unknown_variables_response,
)
from policyengine_api.fastapi_routes.v2.household_calculations.request_models import (
    HouseholdCalculationBody,
)
from policyengine_api.fastapi_routes.v2.household_calculations.response_models import (
    HOUSEHOLD_CALCULATION_ERROR_RESPONSES,
    SUBMISSION_REFUSAL_RESPONSES,
    HouseholdCalculationItem,
    HouseholdCalculationResponse,
    HouseholdCalculationResult,
    HouseholdCalculationSubmittedItem,
    HouseholdCalculationSubmittedResponse,
    HouseholdCalculationSubmittedResult,
)
from policyengine_api.observability.identifiers import OBSERVABILITY_ID_HEADER
from policyengine_api.request_context import current_observability_id
from policyengine_api.services.v2.dynamics.validators import DynamicNotFoundError
from policyengine_api.services.v2.household_calculations.validators import (
    HouseholdCalculationCountryError,
    HouseholdCalculationInputError,
    HouseholdCalculationNotFoundError,
    HouseholdCalculationResultUnreadableError,
    HouseholdCalculationStorageError,
    HouseholdCalculationVariablesUnknownError,
    HouseholdCalculationYearError,
    InlinePolicyParametersMissingError,
)
from policyengine_api.services.v2.households.validators import HouseholdNotFoundError
from policyengine_api.services.v2.policies.validators import (
    PolicyNotFoundError,
    PolicyParametersMissingError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceAnswerUnreadableError,
    SimulationServiceInternalError,
    SimulationServiceInvalidRequestError,
    SimulationServiceUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_api.fastapi_routes.dependencies import (
        NativeRouteDependencies,
        V2HouseholdCalculationResourceService,
    )

OperationT = TypeVar("OperationT")

STORAGE_UNAVAILABLE = "V2 household calculation storage is unavailable"
HOUSEHOLD_CALCULATION_ERROR_MAPPINGS = (
    V2ErrorMapping(
        (
            HouseholdCalculationCountryError,
            HouseholdCalculationYearError,
            HouseholdCalculationInputError,
            SimulationServiceInvalidRequestError,
        ),
        422,
    ),
    V2ErrorMapping(
        (
            HouseholdNotFoundError,
            PolicyNotFoundError,
            DynamicNotFoundError,
            HouseholdCalculationNotFoundError,
        ),
        404,
    ),
    V2ErrorMapping((SimulationServiceUnavailableError,), 503),
    # The simulation service created the job, or may have, so submitting
    # again may create a second one; this is why it is not a 503. The message
    # asks the caller to submit again and says this creates a second job if
    # the first request went through.
    V2ErrorMapping(
        (SimulationServiceAnswerUnreadableError, SimulationServiceInternalError), 502
    ),
    V2ErrorMapping(
        (HouseholdCalculationResultUnreadableError,),
        500,
        "Stored household calculation result is unreadable",
    ),
    V2ErrorMapping(
        (HouseholdCalculationStorageError, V2ConfigurationError),
        503,
        STORAGE_UNAVAILABLE,
    ),
)


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2HouseholdCalculationResourceService]:
    if dependencies.v2_household_calculation_service_factory is not None:
        return dependencies.v2_household_calculation_service_factory
    return _default_v2_household_calculation_service_factory


def _calculation_operation(
    operation: Callable[[], OperationT],
) -> OperationT | JSONResponse:
    return run_v2_operation(
        operation,
        HOUSEHOLD_CALCULATION_ERROR_MAPPINGS,
        fallback_message="V2 household calculation failed",
    )


def build_v2_household_calculation_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the household calculation routes without opening any connection."""
    router = APIRouter(prefix="/v2", responses=HOUSEHOLD_CALCULATION_ERROR_RESPONSES)
    service_factory = _service_factory(dependencies)

    @router.post(
        "/household-calculations",
        response_model=HouseholdCalculationSubmittedResponse,
        status_code=202,
        responses=SUBMISSION_REFUSAL_RESPONSES,
        summary="Calculate a stored household, or one given in the request",
    )
    def submit_household_calculation(
        body: HouseholdCalculationBody,
        response: Response,
    ) -> HouseholdCalculationSubmittedResponse | JSONResponse:
        def submit() -> HouseholdCalculationSubmittedResponse | JSONResponse:
            try:
                calculation = service_factory().submit_calculation(
                    body.to_service_input()
                )
            except (
                PolicyParametersMissingError,
                InlinePolicyParametersMissingError,
            ) as error:
                return v2_missing_parameters_response(
                    str(error), error.missing_parameters
                )
            except HouseholdCalculationVariablesUnknownError as error:
                return v2_unknown_variables_response(
                    str(error), error.unknown_variables
                )
            return HouseholdCalculationSubmittedResponse(
                result=HouseholdCalculationSubmittedResult(
                    item=HouseholdCalculationSubmittedItem.from_submitted(calculation)
                )
            )

        outcome = _calculation_operation(submit)
        # A submission that reached the simulation call bound the observability
        # ID it sent in this worker thread's copy of the request context, which
        # the response middleware doesn't see, so every answer from then on
        # names it. A refusal before the call binds none.
        observability_id = current_observability_id()
        if observability_id is not None:
            headers = (
                outcome.headers if isinstance(outcome, Response) else response.headers
            )
            headers[OBSERVABILITY_ID_HEADER] = observability_id
        return outcome

    @router.get(
        "/household-calculations/{calculation_id}",
        response_model=HouseholdCalculationResponse,
        summary="Read a household calculation and its result",
    )
    def get_household_calculation(
        calculation_id: UUID,
    ) -> HouseholdCalculationResponse | JSONResponse:
        def read() -> HouseholdCalculationResponse:
            calculation = service_factory().get_calculation(calculation_id)
            return HouseholdCalculationResponse(
                result=HouseholdCalculationResult(
                    item=HouseholdCalculationItem.from_read(calculation)
                )
            )

        return _calculation_operation(read)

    return router

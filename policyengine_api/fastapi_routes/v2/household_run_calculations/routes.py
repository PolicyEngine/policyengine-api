"""Native FastAPI route reading extra calculations of household report runs.

An extra calculation calculates more of one side of a household report's
run, such as ``marginal_tax_rate`` or an earnings variation. The simulation
service inserts it in ``household_run_calculations`` and its household
function completes it; reading one reads the row and never calls the
simulation service. No account is needed, as for reading a report.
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
from policyengine_api.fastapi_routes.v2.household_run_calculations.response_models import (  # noqa: E501  # a module path can't be split across lines
    HOUSEHOLD_RUN_CALCULATION_READ_RESPONSES,
    HouseholdRunCalculationItem,
    HouseholdRunCalculationResponse,
    HouseholdRunCalculationResult,
)
from policyengine_api.query_parameters import HouseholdRunCalculationQuery
from policyengine_api.services.v2.household_run_calculations.validators import (
    HouseholdRunCalculationNotFoundError,
    HouseholdRunCalculationResultUnreadableError,
    HouseholdRunCalculationStorageError,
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


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2HouseholdRunCalculationResourceService]:
    if dependencies.v2_household_run_calculation_service_factory is not None:
        return dependencies.v2_household_run_calculation_service_factory
    return _default_v2_household_run_calculation_service_factory


def build_v2_household_run_calculation_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the extra calculation read route without opening any connection."""
    router = APIRouter(prefix="/v2")
    service_factory = _service_factory(dependencies)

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

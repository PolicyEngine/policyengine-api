"""Native FastAPI routes for immutable v2 policies."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from policyengine_api.data.v2.catalog.catalog_selection_validation import (
    MetadataCatalogUnavailableError,
    MetadataCatalogVersionNotFoundError,
)
from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import (
    _default_v2_policy_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorMapping,
    V2RequestTooLargeError,
    run_v2_operation,
    v2_error_response,
)
from policyengine_api.fastapi_routes.v2.policies.request_models import (
    MAXIMUM_POLICY_REQUEST_BYTES,
    PolicyCreateRequest,
)
from policyengine_api.fastapi_routes.v2.policies.response_models import (
    POLICY_ERROR_RESPONSES,
    PolicyDetailResponse,
    PolicyDetailResult,
    PolicyItem,
    PolicyPageResponse,
    PolicyPageResult,
    V2DynamicParametersErrorResponse,
)
from policyengine_api.query_parameters import (
    PolicyCollectionQuery,
    PolicyCreateQuery,
    PolicyDetailQuery,
)
from policyengine_api.services.v2.policies.types import NativePolicyCreationInput
from policyengine_api.services.v2.policies.validators import (
    PolicyCatalogValidationError,
    PolicyContentHashCollisionError,
    PolicyCreationIntegrityError,
    PolicyNotFoundError,
    PolicySetsDynamicParametersError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_api.fastapi_routes.dependencies import (
        NativeRouteDependencies,
        V2PolicyResourceService,
    )


PolicyCreateQueryDependency = Annotated[
    PolicyCreateQuery, Depends(query_dependency(PolicyCreateQuery))
]
PolicyDetailQueryDependency = Annotated[
    PolicyDetailQuery, Depends(query_dependency(PolicyDetailQuery))
]
PolicyCollectionQueryDependency = Annotated[
    PolicyCollectionQuery, Depends(query_dependency(PolicyCollectionQuery))
]


async def enforce_policy_request_size(request: Request) -> None:
    """Bound both declared and actual request bytes before service creation."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError as error:
            msg = "Policy request Content-Length is invalid"
            raise V2RequestTooLargeError(msg) from error
        if declared_length > MAXIMUM_POLICY_REQUEST_BYTES:
            msg = "Policy request body exceeds 1 MiB"
            raise V2RequestTooLargeError(msg)
    if len(await request.body()) > MAXIMUM_POLICY_REQUEST_BYTES:
        msg = "Policy request body exceeds 1 MiB"
        raise V2RequestTooLargeError(msg)


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2PolicyResourceService]:
    if dependencies.v2_policy_service_factory is not None:
        return dependencies.v2_policy_service_factory
    return _default_v2_policy_service_factory


OperationT = TypeVar("OperationT")

# Checked in order, so the collision is matched before its integrity base class.
POLICY_ERROR_MAPPINGS = (
    V2ErrorMapping((PolicyCatalogValidationError,), 400),
    V2ErrorMapping((MetadataCatalogVersionNotFoundError, PolicyNotFoundError), 404),
    V2ErrorMapping(
        (PolicyContentHashCollisionError,),
        409,
        "Policy content hash conflicts with storage",
    ),
    V2ErrorMapping(
        (PolicyCreationIntegrityError,), 500, "Stored policy integrity failed"
    ),
    V2ErrorMapping(
        (V2ConfigurationError, MetadataCatalogUnavailableError, SQLAlchemyError),
        503,
        "V2 policy persistence is unavailable",
    ),
)


def _dynamic_parameters_response(
    error: PolicySetsDynamicParametersError,
) -> JSONResponse:
    """Serialize the 422 refusing a policy that sets a dynamic's parameters."""
    refusal = V2DynamicParametersErrorResponse(
        message=str(error), dynamic_parameters=list(error.parameter_names)
    )
    return JSONResponse(status_code=422, content=refusal.model_dump(mode="json"))


def _policy_operation(
    operation: Callable[[], OperationT],
) -> OperationT | JSONResponse:
    def refused() -> OperationT | JSONResponse:
        try:
            return operation()
        except PolicySetsDynamicParametersError as error:
            return _dynamic_parameters_response(error)

    return run_v2_operation(
        refused,
        POLICY_ERROR_MAPPINGS,
        fallback_message="V2 policy operation failed",
    )


def build_v2_policy_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build native policy routes without opening a database connection."""
    router = APIRouter(prefix="/v2", responses=POLICY_ERROR_RESPONSES)
    service_factory = _service_factory(dependencies)

    @router.post(
        "/policies",
        response_model=PolicyDetailResponse,
        status_code=201,
        responses={
            200: {
                "model": PolicyDetailResponse,
                "description": "Equivalent immutable content already exists.",
            }
        },
        summary="Create or find an immutable policy",
        description=(
            "Binds the policy to the catalog of policyengine_version, or of the "
            "running PolicyEngine.py version when it names none, and stores it "
            "once per content hash. The ID of a parameter's old name is stored "
            "as the ID of its current name in the same version; a policy that "
            "sets one parameter under both names with values that conflict "
            "answers 400. A policy may not set the model's "
            "assumptions, the parameters under gov.simulation (plus simulation "
            "in the US and gov.dynamic in the UK): those answer 422 with code "
            "dynamic_parameters, and "
            "go in a dynamic through POST /v2/dynamics. Answers 201 when it "
            "creates the policy and 200 when identical content is already "
            "stored."
        ),
    )
    def create_policy(
        body: PolicyCreateRequest,
        query: PolicyCreateQueryDependency,
        _size: Annotated[None, Depends(enforce_policy_request_size)],
    ) -> PolicyDetailResponse | JSONResponse:
        if body.country_id != query.country_id:
            return v2_error_response(
                400,
                "Body country_id must match query country_id",
            )

        def create() -> PolicyDetailResponse | JSONResponse:
            result = service_factory().create_policy(
                NativePolicyCreationInput(
                    **body.model_dump(),
                    policyengine_version=query.policyengine_version,
                )
            )
            response = PolicyDetailResponse(
                result=PolicyDetailResult(item=PolicyItem.from_read(result.item))
            )
            if result.created:
                return response
            return JSONResponse(
                status_code=200,
                content=response.model_dump(mode="json"),
            )

        return _policy_operation(create)

    @router.get(
        "/policies/{policy_id}",
        response_model=PolicyDetailResponse,
        summary="Read one immutable policy",
    )
    def get_policy(
        policy_id: UUID,
        query: PolicyDetailQueryDependency,
    ) -> PolicyDetailResponse | JSONResponse:
        def read() -> PolicyDetailResponse:
            item = service_factory().get_policy(
                country_id=query.country_id,
                policy_id=policy_id,
            )
            return PolicyDetailResponse(
                result=PolicyDetailResult(item=PolicyItem.from_read(item))
            )

        return _policy_operation(read)

    @router.get(
        "/policies",
        response_model=PolicyPageResponse,
        summary="List immutable policies",
    )
    def get_policies(
        query: PolicyCollectionQueryDependency,
    ) -> PolicyPageResponse | JSONResponse:
        def read() -> PolicyPageResponse:
            page = service_factory().list_policies(
                country_id=query.country_id,
                tax_benefit_model_id=query.tax_benefit_model_id,
                offset=query.offset,
                limit=query.limit,
            )
            return PolicyPageResponse(result=PolicyPageResult.from_page(page))

        return _policy_operation(read)

    return router

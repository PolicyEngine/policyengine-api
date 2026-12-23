"""Native FastAPI routes for v2 user-household associations."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse, Response

from policyengine_api.fastapi_routes.dependencies import (
    NativeRouteDependencies,
    V2UserHouseholdResourceService,
    _default_v2_user_household_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import v2_error_response
from policyengine_api.fastapi_routes.v2.user_households.request_models import (
    UserHouseholdCreateRequest,
    UserHouseholdPatchRequest,
)
from policyengine_api.fastapi_routes.v2.user_households.response_models import (
    USER_HOUSEHOLD_ERROR_RESPONSES,
    UserHouseholdDetailResponse,
    UserHouseholdDetailResult,
    UserHouseholdItem,
    UserHouseholdPageResponse,
    UserHouseholdPageResult,
)
from policyengine_api.fastapi_routes.v2.user_report_households.move_support import (
    answer_link_moves,
)
from policyengine_api.fastapi_routes.v2.user_report_households.response_models import (
    link_move_responses,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    enforce_user_write_request_size,
    user_resource_operation,
)
from policyengine_api.query_parameters import (
    UserHouseholdCollectionQuery,
    UserHouseholdCreateQuery,
    UserHouseholdDeleteQuery,
    UserHouseholdDetailQuery,
    UserHouseholdUpdateQuery,
)
from policyengine_api.services.v2.identity.types import AccountPrincipal
from policyengine_api.services.v2.user_households.types import UserHouseholdFilter

UserHouseholdCreateQueryDependency = Annotated[
    UserHouseholdCreateQuery, Depends(query_dependency(UserHouseholdCreateQuery))
]
UserHouseholdDetailQueryDependency = Annotated[
    UserHouseholdDetailQuery, Depends(query_dependency(UserHouseholdDetailQuery))
]
UserHouseholdCollectionQueryDependency = Annotated[
    UserHouseholdCollectionQuery,
    Depends(query_dependency(UserHouseholdCollectionQuery)),
]
UserHouseholdUpdateQueryDependency = Annotated[
    UserHouseholdUpdateQuery, Depends(query_dependency(UserHouseholdUpdateQuery))
]
UserHouseholdDeleteQueryDependency = Annotated[
    UserHouseholdDeleteQuery, Depends(query_dependency(UserHouseholdDeleteQuery))
]


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2UserHouseholdResourceService]:
    if dependencies.v2_user_household_service_factory is not None:
        return dependencies.v2_user_household_service_factory
    return _default_v2_user_household_service_factory


def _create_user_household(
    service_factory: Callable[[], V2UserHouseholdResourceService],
    body: UserHouseholdCreateRequest,
    query: UserHouseholdCreateQuery,
    principal: AccountPrincipal,
) -> UserHouseholdDetailResponse | JSONResponse:
    """Create an association once the body and query agree on its country."""
    if body.country_id != query.country_id:
        return v2_error_response(400, "Body country_id must match query country_id")

    def create() -> UserHouseholdDetailResponse:
        item = service_factory().create_user_household(
            principal=principal,
            association_input=body,
        )
        return UserHouseholdDetailResponse(
            result=UserHouseholdDetailResult(item=UserHouseholdItem.from_read(item))
        )

    return user_resource_operation(create)


def build_v2_user_household_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build user association routes without opening a connection.

    Authentication is a router-level dependency, so a missing or invalid
    credential is rejected before query or body validation.
    """
    require_user = dependencies.require_user
    router = APIRouter(
        prefix="/v2",
        responses=USER_HOUSEHOLD_ERROR_RESPONSES,
        dependencies=[
            Depends(require_user),
            Depends(enforce_user_write_request_size),
        ],
    )
    service_factory = _service_factory(dependencies)

    @router.post(
        "/user-households",
        response_model=UserHouseholdDetailResponse,
        status_code=201,
        summary="Save a household for the current user",
        description=(
            "Requires a bearer access token or the PolicyEngine-Unauthenticated-User "
            "header; the owner is taken from that credential. "
            "Accepts legacy_household_id (a v1 household, checked in the v1 "
            "database) or household_id (a v2 household)."
        ),
    )
    def create_user_household(
        body: UserHouseholdCreateRequest,
        query: UserHouseholdCreateQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserHouseholdDetailResponse | JSONResponse:
        return _create_user_household(service_factory, body, query, principal)

    @router.get(
        "/user-households/{association_id}",
        response_model=UserHouseholdDetailResponse,
        summary="Read one of the current user's saved households",
    )
    def get_user_household(
        association_id: UUID,
        query: UserHouseholdDetailQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserHouseholdDetailResponse | JSONResponse:
        def read() -> UserHouseholdDetailResponse:
            item = service_factory().get_user_household(
                principal=principal,
                country_id=query.country_id,
                association_id=association_id,
            )
            return UserHouseholdDetailResponse(
                result=UserHouseholdDetailResult(item=UserHouseholdItem.from_read(item))
            )

        return user_resource_operation(read)

    @router.get(
        "/user-households",
        response_model=UserHouseholdPageResponse,
        summary="List the current user's saved households",
        description=(
            "Archived saved households are listed too; each item's archived says "
            "whether the user archived it."
        ),
    )
    def get_user_households(
        query: UserHouseholdCollectionQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserHouseholdPageResponse | JSONResponse:
        def read() -> UserHouseholdPageResponse:
            page = service_factory().list_user_households(
                principal=principal,
                country_id=query.country_id,
                household_filter=UserHouseholdFilter(
                    household_id=query.household_id,
                    legacy_household_id=query.legacy_household_id,
                ),
                offset=query.offset,
                limit=query.limit,
            )
            return UserHouseholdPageResponse(
                result=UserHouseholdPageResult.from_page(page)
            )

        return user_resource_operation(read)

    @router.patch(
        "/user-households/{association_id}",
        response_model=UserHouseholdDetailResponse,
        responses=link_move_responses(
            USER_HOUSEHOLD_ERROR_RESPONSES,
            conflict=(
                "Or the user-household association is linked to user-report "
                "associations (/v2/user-reports/{user_report_id}/households) and "
                "the update leaves it naming only an API v1 household; or the "
                "association, its links or their user-report associations "
                "changed while the household reports its links move to were "
                "created. Nothing was changed."
            ),
            unprocessable=(
                "Or the household can't be copied into a link's year (inputs for "
                "more than one year, or a value set by a period other than a year "
                "or ETERNITY), or the households service refuses the copy (the "
                "message says why)."
            ),
        ),
        summary="Update or repoint one of the current user's saved households",
        description=(
            "The row keeps its id, owner and creation time. Changing "
            "legacy_household_id repoints the row and re-resolves household_id "
            "from the Stage 11 copy mapping, or clears it. Changing household_id "
            "alone points the row at that v2 household, which must exist in the "
            "same country, and clears legacy_household_id. Supplied together, both "
            "are stored, and household_id must be the copy of legacy_household_id "
            "when one exists. archived true takes the saved household out of the "
            "user's lists in app v3 and false brings it back; the row, its "
            "household and its links stay, and archived can't be null. "
            "An update naming another household moves the "
            "user-household association's links "
            "(/v2/user-reports/{user_report_id}/households): each comes to name a "
            "new household report of that household, or of its copy into the "
            "link's year, under the policies and dynamics of the link's report, "
            "with the variables its current run calculated, created through the "
            "simulation service. A linked association can't be left naming only "
            "an API v1 household (409). A change to the association, its links or "
            "their user-report associations while those household reports are "
            "created answers 409, and a failure creating them answers as adding a "
            "link does; either way nothing changes."
        ),
    )
    def patch_user_household_route(
        association_id: UUID,
        body: UserHouseholdPatchRequest,
        query: UserHouseholdUpdateQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserHouseholdDetailResponse | JSONResponse:
        def patch() -> UserHouseholdDetailResponse:
            item = service_factory().patch_user_household(
                principal=principal,
                country_id=query.country_id,
                association_id=association_id,
                association_input=body,
            )
            return UserHouseholdDetailResponse(
                result=UserHouseholdDetailResult(item=UserHouseholdItem.from_read(item))
            )

        return user_resource_operation(lambda: answer_link_moves(patch))

    @router.delete(
        "/user-households/{association_id}",
        response_model=None,
        status_code=204,
        response_class=Response,
        summary="Delete one of the current user's saved households",
    )
    def delete_user_household_route(
        association_id: UUID,
        query: UserHouseholdDeleteQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> Response | JSONResponse:
        def delete() -> Response:
            service_factory().delete_user_household(
                principal=principal,
                country_id=query.country_id,
                association_id=association_id,
            )
            return Response(status_code=204)

        return user_resource_operation(delete)

    return router

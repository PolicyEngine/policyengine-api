"""Native FastAPI routes for the households linked to a user-report association.

``/v2/user-reports/{user_report_id}/households`` lists the owner's links of
one of their user-report associations naming an economy report or a budget
window, and adds one: one of their user-household associations, for one
year of the report, calculated in a new household report under the
society-wide report's policies and dynamics. ``.../households/{link_id}``
sets the run of that household report the link shows, and deletes the link.
Every route needs a credential, and the owner comes from it.
"""

# No postponed annotations: FastAPI resolves each route's dependency
# annotations at runtime.
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse, Response

from policyengine_api.fastapi_routes.dependencies import (
    NativeRouteDependencies,
    V2UserReportHouseholdResourceService,
    _default_v2_user_report_household_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import V2ErrorMapping
from policyengine_api.fastapi_routes.v2.report_creation_support import (
    REPORT_ERROR_MAPPINGS,
    REPORT_REFUSALS,
    answer_report_creation,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    simulation_resource_operation,
)
from policyengine_api.fastapi_routes.v2.user_report_households.request_models import (
    UserReportHouseholdCreateRequest,
    UserReportHouseholdPatchRequest,
)
from policyengine_api.fastapi_routes.v2.user_report_households.response_models import (
    LINK_CREATE_RESPONSES,
    LINK_DETAIL_RESPONSES,
    LINK_PATCH_RESPONSES,
    UserReportHouseholdDetailResponse,
    UserReportHouseholdDetailResult,
    UserReportHouseholdItem,
    UserReportHouseholdListResponse,
    UserReportHouseholdListResult,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    USER_PERSISTENCE_ERROR_MAPPINGS,
    USER_RESOURCE_ERROR_RESPONSES,
    enforce_user_write_request_size,
    request_size_limit,
    user_resource_operation,
)
from policyengine_api.query_parameters import CountryQuery
from policyengine_api.services.v2.associations.validators import (
    AssociationConflictError,
    AssociationLinkNotFoundError,
    AssociationNotFoundError,
)
from policyengine_api.services.v2.identity.types import AccountPrincipal
from policyengine_api.services.v2.user_report_households.types import (
    HouseholdCopyRefusedError,
)

# A link's body may list as many variables as a household report's, so it
# takes the 1 MiB that POST /v2/reports takes rather than the 256 KiB of
# other user writes.
MAXIMUM_LINK_REQUEST_BYTES = 1024 * 1024
enforce_link_request_size = request_size_limit(
    MAXIMUM_LINK_REQUEST_BYTES, label="1 MiB"
)
CountryQueryDependency = Annotated[
    CountryQuery, Depends(query_dependency(CountryQuery))
]

# Refusals a caller can act on carry their own message and are not logged.
LINK_REFUSALS: tuple[type[Exception], ...] = (
    AssociationNotFoundError,
    AssociationLinkNotFoundError,
    AssociationConflictError,
    HouseholdCopyRefusedError,
    *REPORT_REFUSALS,
)
# Adding a link checks both associations as the user routes do, then
# creates a household report as POST /v2/reports does.
LINK_CREATION_ERROR_MAPPINGS = (
    V2ErrorMapping((AssociationNotFoundError,), 404),
    V2ErrorMapping((AssociationLinkNotFoundError, HouseholdCopyRefusedError), 422),
    V2ErrorMapping((AssociationConflictError,), 409),
    *REPORT_ERROR_MAPPINGS,
    *USER_PERSISTENCE_ERROR_MAPPINGS,
)


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2UserReportHouseholdResourceService]:
    if dependencies.v2_user_report_household_service_factory is not None:
        return dependencies.v2_user_report_household_service_factory
    return _default_v2_user_report_household_service_factory


def _create_link(
    service: V2UserReportHouseholdResourceService,
    *,
    principal: AccountPrincipal,
    query: CountryQuery,
    user_report_id: UUID,
    body: UserReportHouseholdCreateRequest,
) -> UserReportHouseholdDetailResponse | JSONResponse:
    """Add the link; answer 201 when it was stored now, 200 when it already was.

    The failures that name the household report the simulation service
    created, and a browser credential naming a signed-in user, are answered
    as ``answer_report_creation`` says; every other failure is raised, for
    the route's error mappings to answer.
    """
    creation = answer_report_creation(
        lambda: service.create_user_report_household(
            principal=principal,
            country_id=query.country_id,
            user_report_id=user_report_id,
            link_input=body,
        )
    )
    if isinstance(creation, JSONResponse):
        return creation
    response = UserReportHouseholdDetailResponse(
        result=UserReportHouseholdDetailResult(
            item=UserReportHouseholdItem.from_read(creation.item)
        )
    )
    if creation.created:
        return response
    return JSONResponse(status_code=200, content=response.model_dump(mode="json"))


def build_v2_user_report_household_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the link routes without opening a connection.

    Authentication is a router-level dependency, so a missing or invalid
    credential is refused before the query, the body or its size is checked.
    """
    require_user = dependencies.require_user
    router = APIRouter(
        prefix="/v2",
        responses=USER_RESOURCE_ERROR_RESPONSES,
        dependencies=[Depends(require_user)],
    )
    service_factory = _service_factory(dependencies)

    @router.get(
        "/user-reports/{user_report_id}/households",
        response_model=UserReportHouseholdListResponse,
        summary="List the households linked to one of the user's reports",
        description=(
            "Lists the user-household associations linked to the principal's "
            "user-report association, oldest first: each with the year it is "
            "calculated in, the household report calculated for it "
            "(report_id), the run of that report it shows (current_run_id) and "
            "the household the report calculates (household_id), which is the "
            "user-household association's household or its copy into the year. "
            "404 when the principal has no such user-report association."
        ),
    )
    def list_user_report_households(
        user_report_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportHouseholdListResponse | JSONResponse:
        def read() -> UserReportHouseholdListResponse:
            links = service_factory().list_user_report_households(
                principal=principal,
                country_id=query.country_id,
                user_report_id=user_report_id,
            )
            return UserReportHouseholdListResponse(
                result=UserReportHouseholdListResult(
                    items=[UserReportHouseholdItem.from_read(link) for link in links]
                )
            )

        return user_resource_operation(read)

    @router.post(
        "/user-reports/{user_report_id}/households",
        response_model=UserReportHouseholdDetailResponse,
        status_code=201,
        responses=LINK_CREATE_RESPONSES,
        summary="Link a household to one of the user's reports",
        description=(
            "Links one of the principal's user-household associations "
            "(user_household_id) to their user-report association, which must "
            "name an economy report or a budget window. year is the year to "
            "calculate the household in: an economy report's year, which may "
            "be left out, or one year of a budget window, which must be given. "
            "A household report is created through the simulation service, as "
            "POST /v2/reports creates one, for the household under the "
            "report's baseline and reform policies and dynamics, calculating "
            "variables (null: every variable), and the link names it and its "
            "run; the request for the run is recorded for the principal. A "
            "household whose default year or inputs are of another year is "
            "refused with 409 unless copy_into_year is true: then a copy is "
            "linked, with each input by year moved into the link's year and the "
            "default year set to it, nothing aged or uprated; the "
            "user-household association keeps its household. A household that "
            "can't be copied (inputs for more than one year, or a value set by "
            "a period other than a year or ETERNITY) is refused with 422 "
            "whether or not copy_into_year is sent. A link already "
            "stored for the association and year answers 200 with it, and "
            "nothing is created. The link is stored only if neither "
            "association was changed to name another record while the report "
            "was created (409 otherwise)."
        ),
    )
    def create_user_report_household(
        user_report_id: UUID,
        body: UserReportHouseholdCreateRequest,
        query: CountryQueryDependency,
        _size: Annotated[None, Depends(enforce_link_request_size)],
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportHouseholdDetailResponse | JSONResponse:
        def create() -> UserReportHouseholdDetailResponse | JSONResponse:
            return _create_link(
                service_factory(),
                principal=principal,
                query=query,
                user_report_id=user_report_id,
                body=body,
            )

        return simulation_resource_operation(
            create,
            LINK_CREATION_ERROR_MAPPINGS,
            refusals=LINK_REFUSALS,
            event="v2_user_report_household_operation_failed",
            fallback_message="V2 user operation failed",
        )

    @router.patch(
        "/user-reports/{user_report_id}/households/{link_id}",
        response_model=UserReportHouseholdDetailResponse,
        responses=LINK_PATCH_RESPONSES,
        summary="Set the run a linked household shows",
        description=(
            "Sets the run of the link's household report that the link shows "
            "(current_run_id), which must be one of that report's runs (409 "
            "otherwise)."
        ),
    )
    def patch_user_report_household(
        user_report_id: UUID,
        link_id: UUID,
        body: UserReportHouseholdPatchRequest,
        query: CountryQueryDependency,
        _size: Annotated[None, Depends(enforce_user_write_request_size)],
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportHouseholdDetailResponse | JSONResponse:
        def patch() -> UserReportHouseholdDetailResponse:
            link = service_factory().patch_user_report_household(
                principal=principal,
                country_id=query.country_id,
                user_report_id=user_report_id,
                link_id=link_id,
                link_input=body,
            )
            return UserReportHouseholdDetailResponse(
                result=UserReportHouseholdDetailResult(
                    item=UserReportHouseholdItem.from_read(link)
                )
            )

        return user_resource_operation(patch)

    @router.delete(
        "/user-reports/{user_report_id}/households/{link_id}",
        response_model=None,
        status_code=204,
        response_class=Response,
        responses=LINK_DETAIL_RESPONSES,
        summary="Unlink a household from one of the user's reports",
        description=(
            "Deletes the link. The user-report and user-household associations, "
            "the household, its copy and the household report with its runs "
            "stay."
        ),
    )
    def delete_user_report_household(
        user_report_id: UUID,
        link_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> Response | JSONResponse:
        def delete() -> Response:
            service_factory().delete_user_report_household(
                principal=principal,
                country_id=query.country_id,
                user_report_id=user_report_id,
                link_id=link_id,
            )
            return Response(status_code=204)

        return user_resource_operation(delete)

    return router

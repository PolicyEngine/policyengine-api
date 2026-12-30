"""Native FastAPI routes for v2 user-report associations.

The owner routes need a credential. A saved report's ID is also its
shareable link, read without one through ``/v2/shared-reports``.

A team report is a user-report association with no user, which
PolicyEngine's servers set up for the team to share. A server whose token
carries the team-report permission creates, changes and deletes one through
``/v2/team-reports``, which runs the same route code and service functions as
``/v2/user-reports`` with a ``TeamReportPrincipal`` in place of the user.
"""

from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse, Response

from policyengine_api.fastapi_routes.dependencies import (
    NativeRouteDependencies,
    V2UserReportResourceService,
    _default_v2_user_report_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorResponse,
    v2_error_response,
)
from policyengine_api.fastapi_routes.v2.user_report_households.move_support import (
    answer_link_moves,
)
from policyengine_api.fastapi_routes.v2.user_report_households.response_models import (
    link_move_responses,
)
from policyengine_api.fastapi_routes.v2.user_reports.request_models import (
    UserReportCreateRequest,
    UserReportPatchRequest,
)
from policyengine_api.fastapi_routes.v2.user_reports.response_models import (
    SharedUserReportDetailResponse,
    SharedUserReportDetailResult,
    SharedUserReportItem,
    UserReportDetailResponse,
    UserReportDetailResult,
    UserReportItem,
    UserReportPageResponse,
    UserReportPageResult,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    USER_RESOURCE_ERROR_RESPONSES,
    enforce_user_write_request_size,
    user_resource_operation,
)
from policyengine_api.libs.server_credentials import (
    SERVER_ACCESS_PERMISSION,
    TEAM_REPORT_PERMISSION,
)
from policyengine_api.query_parameters import (
    CountryQuery,
    UserReportCollectionQuery,
)
from policyengine_api.services.v2.identity.types import (
    AccountPrincipal,
    TeamReportPrincipal,
    UserReportPrincipal,
)

# The team-report routes' paths under /v2.
TEAM_REPORTS_PATH = "/team-reports"
TEAM_REPORT_PATH = f"{TEAM_REPORTS_PATH}/{{association_id}}"

# Only a saved report's writes can refuse its budget window or current run.
SAVED_REPORT_WRITE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {
        **USER_RESOURCE_ERROR_RESPONSES[400],
        "description": (
            f"{USER_RESOURCE_ERROR_RESPONSES[400]['description']} Or "
            "budget_window_years disagrees with the budget window of the "
            "detailed-save report the saved report names. Or current_run_id "
            "is not a run of that report (a budget window's budget-window run, "
            "else one of its report runs), or the saved report names no "
            "detailed-save report. Or, on a create, the user-report "
            "association named by copied_from_user_report_id names another "
            "report. Or an update of a team report sends archived: a team "
            "report can't be archived."
        ),
    },
}
SHARED_REPORT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {
        "model": V2ErrorResponse,
        "description": "No saved report has this ID in this country.",
    },
    422: {
        "model": V2ErrorResponse,
        "description": "The ID or the query does not match the schema.",
    },
    500: USER_RESOURCE_ERROR_RESPONSES[500],
    503: USER_RESOURCE_ERROR_RESPONSES[503],
}
TEAM_REPORT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **USER_RESOURCE_ERROR_RESPONSES,
    401: {
        "model": V2ErrorResponse,
        "description": "No server credential, or one that is not valid.",
    },
    403: {
        "model": V2ErrorResponse,
        "description": (
            "The caller is not a server whose token carries the "
            f"{TEAM_REPORT_PERMISSION} permission."
        ),
    },
    404: {
        "model": V2ErrorResponse,
        "description": (
            "No team report this server created has this ID in this country."
        ),
    },
}
TEAM_REPORT_CALLER = (
    "Requires a client-credentials token of a PolicyEngine server, carrying "
    f"the {SERVER_ACCESS_PERMISSION} permission, as every server's token must, "
    f"and the {TEAM_REPORT_PERMISSION} permission: 401 without a valid "
    f"credential or without {SERVER_ACCESS_PERMISSION}, and 403 for a user's "
    f"credential or a server without {TEAM_REPORT_PERMISSION}. A team "
    "report is a user-report association with no user; it records the "
    "client ID of the server that created it, and only that server reads, "
    "changes or deletes it here (404 for any other). No user's listing "
    "holds it, and anyone holding its ID reads it through "
    "GET /v2/shared-reports/{id}. It names a detailed-save report "
    "(report_id) or a v1 report output (legacy_report_id), as a user's "
    "association does, and links to no user-policy association "
    "(user_policy_id and baseline_user_policy_id are refused with 400). "
    "Its last_run_at is set by API v1, whatever the request sends: the time "
    "it was saved, or the time an update last changed its report_id, "
    "legacy_report_id or current run."
)


CountryQueryDependency = Annotated[
    CountryQuery, Depends(query_dependency(CountryQuery))
]
UserReportCollectionQueryDependency = Annotated[
    UserReportCollectionQuery, Depends(query_dependency(UserReportCollectionQuery))
]


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2UserReportResourceService]:
    if dependencies.v2_user_report_service_factory is not None:
        return dependencies.v2_user_report_service_factory
    return _default_v2_user_report_service_factory


def _create_user_report(
    service_factory: Callable[[], V2UserReportResourceService],
    body: UserReportCreateRequest,
    query: CountryQuery,
    principal: UserReportPrincipal,
) -> UserReportDetailResponse | JSONResponse:
    """Create an association once the body and query agree on its country."""
    if body.country_id != query.country_id:
        return v2_error_response(400, "Body country_id must match query country_id")

    def create() -> UserReportDetailResponse:
        item = service_factory().create_user_report(
            principal=principal,
            association_input=body,
        )
        return UserReportDetailResponse(
            result=UserReportDetailResult(item=UserReportItem.from_read(item))
        )

    return user_resource_operation(create)


def _get_user_report(
    service_factory: Callable[[], V2UserReportResourceService],
    association_id: UUID,
    query: CountryQuery,
    principal: UserReportPrincipal,
) -> UserReportDetailResponse | JSONResponse:
    """Read one of the principal's associations."""

    def read() -> UserReportDetailResponse:
        item = service_factory().get_user_report(
            principal=principal,
            country_id=query.country_id,
            association_id=association_id,
        )
        return UserReportDetailResponse(
            result=UserReportDetailResult(item=UserReportItem.from_read(item))
        )

    return user_resource_operation(read)


def _patch_user_report_operation(
    service_factory: Callable[[], V2UserReportResourceService],
    association_id: UUID,
    body: UserReportPatchRequest,
    query: CountryQuery,
    principal: UserReportPrincipal,
) -> Callable[[], UserReportDetailResponse]:
    """Return the service call that updates one of the principal's associations.

    It updates the supplied fields. Each route runs it through
    ``user_resource_operation``; the user route first wraps it in
    ``answer_link_moves``, since a user's update naming another report moves
    the association's household links.
    """

    def patch() -> UserReportDetailResponse:
        item = service_factory().patch_user_report(
            principal=principal,
            country_id=query.country_id,
            association_id=association_id,
            association_input=body,
        )
        return UserReportDetailResponse(
            result=UserReportDetailResult(item=UserReportItem.from_read(item))
        )

    return patch


def _delete_user_report(
    service_factory: Callable[[], V2UserReportResourceService],
    association_id: UUID,
    query: CountryQuery,
    principal: UserReportPrincipal,
) -> Response | JSONResponse:
    """Delete one of the principal's associations."""

    def delete() -> Response:
        service_factory().delete_user_report(
            principal=principal,
            country_id=query.country_id,
            association_id=association_id,
        )
        return Response(status_code=204)

    return user_resource_operation(delete)


def build_v2_user_report_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build user association routes without opening a connection.

    Authentication is a router-level dependency, so a missing or invalid
    credential is rejected before query or body validation.
    """
    require_user = dependencies.require_user
    router = APIRouter(
        prefix="/v2",
        responses=USER_RESOURCE_ERROR_RESPONSES,
        dependencies=[
            Depends(require_user),
            Depends(enforce_user_write_request_size),
        ],
    )
    service_factory = _service_factory(dependencies)

    @router.post(
        "/user-reports",
        response_model=UserReportDetailResponse,
        status_code=201,
        responses=SAVED_REPORT_WRITE_RESPONSES,
        summary="Save a report for the current user",
        description=(
            "Requires a bearer access token or the PolicyEngine-Unauthenticated-User "
            "header; the owner is taken from that credential. Names a "
            "detailed-save report (report_id), which must be stored in the "
            "country (404 otherwise), or a v1 report output (legacy_report_id), "
            "checked in the v1 database; naming both is refused with 400, since "
            "v1 report numbers are not connected to detailed-save reports. A "
            "request naming a detailed-save report must give that report's "
            "budget window as budget_window_years, or null for a report without "
            "a window of two or more years; otherwise it is refused with 400. An "
            "optional user_policy_id must name the same user's saved policy in "
            "the same country. A saved report naming a detailed-save report "
            "answers last_run_at as the owner's newest request for one of that "
            "report's runs through /v2/reports, or null, whatever the request "
            "sends; one naming only a v1 report output keeps the value sent. "
            "An optional current_run_id is the run of the detailed-save report "
            "the saved report's page shows, as GET /v2/reports/{id}?run_id= "
            "takes it: one of its report runs, or a budget window's "
            "budget-window run (400 otherwise); without it the saved report "
            "has no current run. An optional copied_from_user_report_id names "
            "the user-report association, of any owner, that the saved report "
            "is a copy of: it must be in the same country (422 otherwise) and "
            "name the same detailed-save report or v1 report output (400 "
            "otherwise). The answer's owner_chooses_run is true when the "
            "owner is an author or admin, or when the association copied from "
            "has it true; it never changes after the create."
        ),
    )
    def create_user_report(
        body: UserReportCreateRequest,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportDetailResponse | JSONResponse:
        return _create_user_report(service_factory, body, query, principal)

    @router.get(
        "/user-reports/{association_id}",
        response_model=UserReportDetailResponse,
        summary="Read one of the current user's saved reports",
    )
    def get_user_report(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportDetailResponse | JSONResponse:
        return _get_user_report(service_factory, association_id, query, principal)

    @router.get(
        "/user-reports",
        response_model=UserReportPageResponse,
        summary="List the current user's saved reports",
        description=(
            "Archived saved reports are listed too; each item's archived says "
            "whether the user archived it. With user_household_id, only the "
            "user-report associations that include that user-household "
            "association of the user's are listed: those naming a household "
            "report of its household, and the society-wide ones it is linked "
            "to (/v2/user-reports/{user_report_id}/households). Another "
            "person's user-household association, or an unknown ID, lists "
            "none."
        ),
    )
    def get_user_reports(
        query: UserReportCollectionQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportPageResponse | JSONResponse:
        def read() -> UserReportPageResponse:
            page = service_factory().list_user_reports(
                principal=principal,
                country_id=query.country_id,
                legacy_report_id=query.legacy_report_id,
                user_household_id=query.user_household_id,
                offset=query.offset,
                limit=query.limit,
            )
            return UserReportPageResponse(result=UserReportPageResult.from_page(page))

        return user_resource_operation(read)

    @router.patch(
        "/user-reports/{association_id}",
        response_model=UserReportDetailResponse,
        responses={
            **SAVED_REPORT_WRITE_RESPONSES,
            **link_move_responses(
                USER_RESOURCE_ERROR_RESPONSES,
                conflict=(
                    "Or the user-report association has household links "
                    "(/v2/user-reports/{user_report_id}/households) and the "
                    "update names a report that isn't an economy report or a "
                    "budget window, or leaves it naming only an API v1 "
                    "report; or the association or its links changed while the "
                    "household reports its links move to were created. Nothing "
                    "was changed."
                ),
                unprocessable=(
                    "Or a linked household can't be copied into the new report's "
                    "first year (inputs for more than one year, or a value set by "
                    "a period other than a year or ETERNITY), or the households "
                    "service refuses the copy (the message says why)."
                ),
            ),
        },
        summary="Update or repoint one of the current user's saved reports",
        description=(
            "Updates the fields sent. Naming both report_id and "
            "legacy_report_id is refused with 400. A saved report that names an "
            "API v1 report output, alone or beside the detailed-save report the "
            "move of API v1 report outputs made of it, drops its legacy_report_id "
            "when the update names a detailed-save report (report_id) that "
            "isn't the one it already names; naming a legacy_report_id for a "
            "saved report that names a detailed-save report is refused with "
            "400. "
            "A saved report that names a detailed-save "
            "report after the update, and whose report_id or last_run_at the "
            "request sends, answers last_run_at as the owner's newest request for "
            "one of that report's runs through /v2/reports, or null. "
            "current_run_id sets the run of the detailed-save report the page "
            "shows, which must be one of the runs of the report the update "
            "leaves named (400 otherwise), and null clears it; an update naming "
            "another report clears it unless it gives one of that report's "
            "runs. Only the owner can change it. archived true takes the saved "
            "report out of the user's lists in app v3 and false brings it back; "
            "the row, its report and its links stay, its shared and published "
            "reads say it, and archived can't be null. show_households true lists "
            "the households linked to the saved report at its link (GET "
            "/v2/shared-reports/{association_id}), including ones added later, "
            "and false hides them; it can't be null, and an update naming "
            "another report keeps it. A published "
            "saved report (/v2/user-reports/{id}/publication) can't name another "
            "report, or have its name, the page's title, cleared, until the page "
            "is withdrawn (409). An update naming another report moves the "
            "user-report association's household links "
            "(/v2/user-reports/{user_report_id}/households): each comes to name a "
            "new household report of the household it calculates, under the new "
            "report's baseline and reform policies and dynamics, with the "
            "variables its current run calculated, created through the "
            "simulation service. The new report must be an economy report or a "
            "budget window (409 otherwise). A link for a year the new report "
            "doesn't calculate moves to that report's first year, where its "
            "household report calculates a copy of the household with the same "
            "values; the saved household stays as it was. When the same saved "
            "household has another link ending in that year, one of the two "
            "stays. A household that can't be copied answers 422. A "
            "change to the association or its links while those household "
            "reports are created answers 409, and a failure creating them "
            "answers as adding a link does; either way nothing changes."
        ),
    )
    def patch_user_report_route(
        association_id: UUID,
        body: UserReportPatchRequest,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> UserReportDetailResponse | JSONResponse:
        patch = _patch_user_report_operation(
            service_factory, association_id, body, query, principal
        )
        # The update moves the association's household links when it names
        # another report; a failure creating their household reports is
        # answered as adding a link answers it.
        return user_resource_operation(lambda: answer_link_moves(patch))

    @router.delete(
        "/user-reports/{association_id}",
        response_model=None,
        status_code=204,
        response_class=Response,
        summary="Delete one of the current user's saved reports",
        description=(
            "Deletes the saved report; the detailed-save report it names stays. "
            "A published saved report's public page is deleted with it."
        ),
    )
    def delete_user_report_route(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[AccountPrincipal, Depends(require_user)],
    ) -> Response | JSONResponse:
        return _delete_user_report(service_factory, association_id, query, principal)

    return router


def build_v2_team_report_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the team-report routes without opening a connection.

    The permission check is a router-level dependency, so a caller without
    the permission is refused before query or body validation. Each route
    runs the user-report route's own code with the team-report principal.
    """
    require_team_server = dependencies.require_team_report_server
    router = APIRouter(
        prefix="/v2",
        responses=TEAM_REPORT_ERROR_RESPONSES,
        dependencies=[
            Depends(require_team_server),
            Depends(enforce_user_write_request_size),
        ],
    )
    service_factory = _service_factory(dependencies)

    @router.post(
        TEAM_REPORTS_PATH,
        response_model=UserReportDetailResponse,
        status_code=201,
        responses=SAVED_REPORT_WRITE_RESPONSES,
        summary="Save a team report, a user-report association with no user",
        description=(
            f"{TEAM_REPORT_CALLER} Otherwise the same as POST /v2/user-reports, "
            "and answered the same way with user_id null."
        ),
    )
    def create_team_report(
        body: UserReportCreateRequest,
        query: CountryQueryDependency,
        principal: Annotated[TeamReportPrincipal, Depends(require_team_server)],
    ) -> UserReportDetailResponse | JSONResponse:
        return _create_user_report(service_factory, body, query, principal)

    @router.get(
        TEAM_REPORT_PATH,
        response_model=UserReportDetailResponse,
        summary="Read a team report this server created",
        description=(
            f"{TEAM_REPORT_CALLER} Answers the whole association, as "
            "GET /v2/user-reports/{id} does, with user_id null."
        ),
    )
    def get_team_report(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[TeamReportPrincipal, Depends(require_team_server)],
    ) -> UserReportDetailResponse | JSONResponse:
        return _get_user_report(service_factory, association_id, query, principal)

    @router.patch(
        TEAM_REPORT_PATH,
        response_model=UserReportDetailResponse,
        responses=SAVED_REPORT_WRITE_RESPONSES,
        summary="Update or repoint a team report",
        description=(
            f"{TEAM_REPORT_CALLER} Otherwise the same as "
            "PATCH /v2/user-reports/{id}, for team reports only, except that a "
            "team report can't be archived: an update sending archived is "
            "refused with 400."
        ),
    )
    def patch_team_report(
        association_id: UUID,
        body: UserReportPatchRequest,
        query: CountryQueryDependency,
        principal: Annotated[TeamReportPrincipal, Depends(require_team_server)],
    ) -> UserReportDetailResponse | JSONResponse:
        # A team report has no household links, so its update moves none.
        return user_resource_operation(
            _patch_user_report_operation(
                service_factory, association_id, body, query, principal
            )
        )

    @router.delete(
        TEAM_REPORT_PATH,
        response_model=None,
        status_code=204,
        response_class=Response,
        summary="Delete a team report",
        description=(
            f"{TEAM_REPORT_CALLER} Deletes the team report; the report it "
            "names, detailed-save or v1, stays."
        ),
    )
    def delete_team_report(
        association_id: UUID,
        query: CountryQueryDependency,
        principal: Annotated[TeamReportPrincipal, Depends(require_team_server)],
    ) -> Response | JSONResponse:
        return _delete_user_report(service_factory, association_id, query, principal)

    return router


def build_v2_shared_report_router(
    dependencies: NativeRouteDependencies,
) -> APIRouter:
    """Build the credential-free read of a saved report by its link."""
    router = APIRouter(prefix="/v2", responses=SHARED_REPORT_ERROR_RESPONSES)
    service_factory = _service_factory(dependencies)

    @router.get(
        "/shared-reports/{association_id}",
        response_model=SharedUserReportDetailResponse,
        summary="Read a saved report by its shareable link",
        description=(
            "Needs no credential: a saved report's ID is its link, and anyone "
            "holding it can read the report. The owner and the owner's "
            "saved-reform IDs are left out; the reform the report was compared "
            "with is named instead. current_run_id is the run of the "
            "detailed-save report the page shows. households lists the "
            "households linked to the user-report association, in the order "
            "they were added, while its owner shows them (show_households, "
            "which PATCH /v2/user-reports/{association_id} sets), and is empty "
            "otherwise: each link's id, the user-household association's name, "
            "the year, the household report's report_id, the household_id it "
            "calculates, and current_run_id, the run of that household report "
            "the page shows. The owner's user_id and user_household_id are left "
            "out. "
            "owner_chooses_run is true when the "
            "saved report's runs change only when its owner chooses, and the "
            "user-report association it may be a copy of is left out. archived "
            "is true when the owner archived the saved report: app v3 still "
            "shows its page to anyone holding the link, saying it is archived."
        ),
    )
    def get_shared_report(
        association_id: UUID,
        query: CountryQueryDependency,
    ) -> SharedUserReportDetailResponse | JSONResponse:
        def read() -> SharedUserReportDetailResponse:
            item = service_factory().get_shared_user_report(
                country_id=query.country_id,
                association_id=association_id,
            )
            return SharedUserReportDetailResponse(
                result=SharedUserReportDetailResult(
                    item=SharedUserReportItem.from_read(item)
                )
            )

        return user_resource_operation(read)

    return router

"""Native FastAPI routes for v2 reports.

The routes need no user credential: a user keeps a report through
``/v2/user-reports``. A create or re-run may send one (a bearer access
token, the unauthenticated-user header, or a server's forwarded user), and
the request is then recorded for that user, naming the run it ended on.
Reports, their runs and results are read from the
detailed-save tables the simulation service and its Modal workers write;
reading never calls the simulation service and never starts a run. A report
is an economy report, a household report or a budget window, which its
``kind`` names. Creating a report checks it, has the simulation service
create and start it, and reads it back. Running a report again checks it as
a new report of its kind is checked, has the simulation service start its
new run, and reads the report back; listing its runs reads them, newest
first.
"""

# No postponed annotations: FastAPI resolves each route's dependency
# annotations at runtime, and the requester's names a dependency local to the
# router builder.
from collections.abc import Callable
from typing import Annotated, Any, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends
from starlette.responses import JSONResponse

from policyengine_api.fastapi_routes.dependencies import (
    NativeRouteDependencies,
    V2StoredReportResourceService,
    _default_v2_stored_report_service_factory,
)
from policyengine_api.fastapi_routes.query_parameters import query_dependency
from policyengine_api.fastapi_routes.v2.errors_support import (
    BEARER_CHALLENGE,
    V2ErrorMapping,
    v2_error_response,
)
from policyengine_api.fastapi_routes.v2.reports.request_models import (
    ReportCreateRequest,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    CREATE_RESPONSES,
    READ_RESPONSES,
    REPORT_ERROR_RESPONSES,
    CreatedReportUnreadableResponse,
    ReportDetailResponse,
    ReportDetailResult,
    ReportListResponse,
    ReportListResult,
    ReportRunNotRecordedResponse,
    UnavailableAfterReportCreatedResponse,
    report_item,
    report_summary_item,
)
from policyengine_api.fastapi_routes.v2.reports.run_models import (
    RERUN_RESPONSES,
    RUN_LIST_RESPONSES,
    ReportRerunConflictResponse,
    ReportRerunRequest,
    ReportRunListResponse,
    RerunReportUnreadableResponse,
    report_run_list_result,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    SUBMISSION_ERROR_MAPPINGS,
    SUBMISSION_REFUSALS,
    created_record_unreadable_answer,
    simulation_resource_operation,
    unavailable_after_creation_answer,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    request_size_limit,
)
from policyengine_api.query_parameters import (
    ReportCollectionQuery,
    ReportCreateQuery,
    ReportDetailQuery,
    ReportRunsQuery,
)
from policyengine_api.services.v2.identity.types import AccountPrincipal
from policyengine_api.services.v2.identity.validators import (
    StandardUserRequiresSignInError,
)
from policyengine_api.services.v2.report_run_records.validators import (
    ReportRunRecordStorageError,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceConflictError,
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.household_results.types import (
    HouseholdResultUnreadableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    BudgetWindowYearNotFoundError,
    CliffsNotAvailableError,
    CreatedReportUnreadableError,
    ForcedRerunRequiresAdminError,
    ForcedRerunRequiresSignInError,
    NotABudgetWindowError,
    ReportRunNotFoundError,
    ReportRunNotRecordedError,
    ReportStorageError,
    RerunReportUnreadableError,
    StoredReportNotFoundError,
    VariablesNotAvailableError,
)

# A household report's list of variables holds up to 10,000 names: a list
# of that many names of 60 characters is about 615 KiB of JSON, within the
# limit, though one of that many 255-character names (about 2.5 MiB) is not.
MAXIMUM_REPORT_REQUEST_BYTES = 1024 * 1024
enforce_report_request_size = request_size_limit(
    MAXIMUM_REPORT_REQUEST_BYTES, label="1 MiB"
)
ReportCreateQueryDependency = Annotated[
    ReportCreateQuery, Depends(query_dependency(ReportCreateQuery))
]
ReportCollectionQueryDependency = Annotated[
    ReportCollectionQuery, Depends(query_dependency(ReportCollectionQuery))
]
ReportDetailQueryDependency = Annotated[
    ReportDetailQuery, Depends(query_dependency(ReportDetailQuery))
]
ReportRunsQueryDependency = Annotated[
    ReportRunsQuery, Depends(query_dependency(ReportRunsQuery))
]

# Refusals a caller can act on carry their own message and are not logged.
REPORT_REFUSALS: tuple[type[Exception], ...] = (
    StoredReportNotFoundError,
    ReportRunNotFoundError,
    BudgetWindowYearNotFoundError,
    ForcedRerunRequiresAdminError,
    CliffsNotAvailableError,
    VariablesNotAvailableError,
    NotABudgetWindowError,
    *SUBMISSION_REFUSALS,
)
REPORT_ERROR_MAPPINGS = (
    V2ErrorMapping(
        (
            StoredReportNotFoundError,
            ReportRunNotFoundError,
            BudgetWindowYearNotFoundError,
        ),
        404,
    ),
    V2ErrorMapping((ForcedRerunRequiresAdminError,), 403),
    V2ErrorMapping(
        (CliffsNotAvailableError, VariablesNotAvailableError, NotABudgetWindowError),
        422,
    ),
    *SUBMISSION_ERROR_MAPPINGS,
    V2ErrorMapping(
        (
            EconomyResultUnreadableError,
            HouseholdResultUnreadableError,
            BudgetWindowResultUnreadableError,
        ),
        500,
        "The report's stored result cannot be read",
    ),
    # SUBMISSION_ERROR_MAPPINGS answers a missing v2 database configuration.
    V2ErrorMapping(
        (ReportStorageError, ReportRunRecordStorageError),
        503,
        "V2 report storage is unavailable",
    ),
)


def _service_factory(
    dependencies: NativeRouteDependencies,
) -> Callable[[], V2StoredReportResourceService]:
    if dependencies.v2_stored_report_service_factory is not None:
        return dependencies.v2_stored_report_service_factory
    return _default_v2_stored_report_service_factory


OperationT = TypeVar("OperationT")


def _report_operation(
    operation: Callable[[], OperationT],
) -> OperationT | JSONResponse:
    return simulation_resource_operation(
        operation,
        REPORT_ERROR_MAPPINGS,
        refusals=REPORT_REFUSALS,
        event="v2_report_operation_failed",
        fallback_message="V2 report operation failed",
    )


def _read_path(report_id: UUID, country_id: str, run_id: UUID) -> str:
    """Return the path that reads the report with its run ``run_id``."""
    return f"/v2/reports/{report_id}?country_id={country_id}&run_id={run_id}"


def _rerun_unreadable_message(error: RerunReportUnreadableError) -> str:
    """Say where to read the run a re-run started, or its report's runs.

    A budget window's answer that named no window run names no run to read,
    so the message points to the report's run list.
    """
    started = f"The simulation service started a run of report {error.report_id}"
    if error.run_id is None:
        return (
            f"{started}, but its answer named no budget-window run. Find the run "
            f"with GET /v2/reports/{error.report_id}/runs?country_id="
            f"{error.country_id} rather than running it again."
        )
    return (
        f"{started}, but the report could not be read back. Read it with GET "
        f"{_read_path(error.report_id, error.country_id, error.run_id)} rather "
        "than running it again."
    )


def _requester_refused(
    error: StandardUserRequiresSignInError | ForcedRerunRequiresSignInError,
) -> JSONResponse:
    """Answer a browser credential naming a signed-in user, as user routes do."""
    return v2_error_response(
        401, str(error), headers={"WWW-Authenticate": BEARER_CHALLENGE}
    )


def _read_report(
    service: V2StoredReportResourceService,
    report_id: UUID,
    query: ReportDetailQuery,
    requester: AccountPrincipal | None,
) -> ReportDetailResponse | JSONResponse:
    """Read the report, or one year of its budget window when the query names one.

    A browser credential naming a signed-in user is refused with a 401.
    """
    try:
        if query.year is None:
            report = service.get_report(
                country_id=query.country_id,
                report_id=report_id,
                run_id=query.run_id,
                requester=requester,
            )
        else:
            report = service.get_budget_window_year(
                country_id=query.country_id,
                report_id=report_id,
                year=query.year,
                run_id=query.run_id,
                requester=requester,
            )
    except StandardUserRequiresSignInError as error:
        return _requester_refused(error)
    return ReportDetailResponse(result=ReportDetailResult(item=report_item(report)))


def _list_or_search(
    service: V2StoredReportResourceService,
    query: ReportCollectionQuery,
    requester: AccountPrincipal | None,
) -> ReportListResponse | JSONResponse:
    """List the reports the query names, or find those with its key.

    Each is read as the requester sees it; a browser credential naming a
    signed-in user is refused with a 401.
    """
    try:
        if query.dataset_independent_key is None:
            reports = service.list_reports(
                country_id=query.country_id,
                report_ids=query.report_id,
                requester=requester,
            )
        else:
            reports = service.search_reports(
                country_id=query.country_id,
                dataset_independent_key=query.dataset_independent_key,
                requester=requester,
            )
    except StandardUserRequiresSignInError as error:
        return _requester_refused(error)
    return ReportListResponse(
        result=ReportListResult(
            items=[report_summary_item(report) for report in reports]
        )
    )


# The two routes that record a request take its user's credential, but
# optionally: FastAPI lists the schemes a credential may use, and an empty
# requirement says a request may send none.
OPTIONAL_USER_CREDENTIAL: dict[str, Any] = {"security": [{}]}


def _not_recorded(error: ReportRunNotRecordedError) -> JSONResponse:
    """Answer a run whose request could not be recorded with 503 naming the run.

    The failure logged is the record's own, the error's cause.
    """
    cause = error.__cause__
    return unavailable_after_creation_answer(
        "v2_report_run_not_recorded",
        cause if isinstance(cause, Exception) else error,
        ReportRunNotRecordedResponse(
            message=str(error),
            report_id=error.report_id,
            run_id=error.run_id,
        ),
    )


def _create_report(
    service: V2StoredReportResourceService,
    body: ReportCreateRequest,
    requester: AccountPrincipal | None,
) -> ReportDetailResponse | JSONResponse:
    """Create the report and answer it as stored.

    A report the simulation service created answers 502 with its
    ``report_id`` and ``run_id`` when it cannot be read back, and 503 with
    its ``report_id`` when the service failed its run; one whose request
    could not be recorded for its user answers 503 with its ``report_id``
    and ``run_id``. A requester's unauthenticated credential naming a
    signed-in user answers 401. Every other failure is raised, for the
    route's error mappings to answer.
    """
    try:
        report = service.create_report(body, requester=requester)
    except StandardUserRequiresSignInError as error:
        return _requester_refused(error)
    except ReportRunNotRecordedError as error:
        return _not_recorded(error)
    except CreatedReportUnreadableError as error:
        return created_record_unreadable_answer(
            "v2_created_report_unreadable",
            error,
            CreatedReportUnreadableResponse(
                message=(
                    f"The simulation service created report {error.report_id}, "
                    "but it could not be read back. Read it with GET "
                    f"{_read_path(error.report_id, error.country_id, error.run_id)} "
                    "rather than submitting it again."
                ),
                report_id=error.report_id,
                run_id=error.run_id,
            ),
        )
    except SimulationServiceUnavailableError as error:
        if error.created_record_id is None:
            raise
        return unavailable_after_creation_answer(
            "v2_report_unavailable_after_creation",
            error,
            UnavailableAfterReportCreatedResponse(
                message=str(error), report_id=error.created_record_id
            ),
        )
    return ReportDetailResponse(result=ReportDetailResult(item=report_item(report)))


def _rerun_report(
    service: V2StoredReportResourceService,
    *,
    country_id: str,
    report_id: UUID,
    body: ReportRerunRequest,
    requester: AccountPrincipal | None,
) -> ReportDetailResponse | JSONResponse:
    """Run the report again, as ``body`` asks; answer it with the run it ended on.

    The simulation service's refusal to run it again now answers 409 with
    the run it names; a report that cannot be read back once its run started
    answers 502 with its ``report_id`` and ``run_id`` (null, pointing to the
    report's run list, when a budget window's answer named no window run);
    and a run whose request could not be recorded for its user answers 503
    with its ``report_id`` and ``run_id``. A requester's unauthenticated
    credential naming a signed-in user answers 401. Every other failure is
    raised, for the route's error mappings to answer.
    """
    try:
        report = service.rerun_report(
            country_id=country_id,
            report_id=report_id,
            force=body.force,
            include_cliffs=body.include_cliffs,
            variables=body.variables,
            requester=requester,
        )
    except (StandardUserRequiresSignInError, ForcedRerunRequiresSignInError) as error:
        return _requester_refused(error)
    except ReportRunNotRecordedError as error:
        return _not_recorded(error)
    except SimulationServiceConflictError as error:
        conflict = ReportRerunConflictResponse(message=str(error), run_id=error.run_id)
        return JSONResponse(status_code=409, content=conflict.model_dump(mode="json"))
    except RerunReportUnreadableError as error:
        return created_record_unreadable_answer(
            "v2_rerun_report_unreadable",
            error,
            RerunReportUnreadableResponse(
                message=_rerun_unreadable_message(error),
                report_id=error.report_id,
                run_id=error.run_id,
            ),
        )
    return ReportDetailResponse(result=ReportDetailResult(item=report_item(report)))


def _add_report_run_routes(
    router: APIRouter,
    service_factory: Callable[[], V2StoredReportResourceService],
    optional_user: Callable[..., AccountPrincipal | None],
) -> None:
    """Add the routes that run a report again and list its runs."""

    @router.post(
        "/reports/{report_id}/runs",
        response_model=ReportDetailResponse,
        status_code=201,
        responses=RERUN_RESPONSES,
        openapi_extra=OPTIONAL_USER_CREDENTIAL,
        summary="Run a report again",
        description=(
            "Checks the report as a new report of its kind is checked (the "
            "country has economy reports, or household calculations for a "
            "household report, and each policy its simulations name is stored and "
            "sets only parameters the running catalog version has), then has the "
            "simulation service create the report's new run on its default "
            "worker's PolicyEngine.py version, and start it, or join the run "
            "already pending, running or succeeded on those versions, once the "
            "simulation service finds runs by key. Every earlier run is kept. "
            "Only an admin user may send force (401 without a user credential, "
            "403 below admin, before anything is asked). Without force, each "
            "side reuses a run of its own simulation that succeeded on those "
            "versions; with force, both simulations are calculated again. A "
            "household report's sides are always calculated again, so force "
            "changes nothing for it. A household report's re-run may list the "
            "variables its new runs calculate (variables), checked as a new "
            "household report's are; any other report listing variables "
            "answers 422 before anything is asked. A run the re-run joins keeps "
            "the variables it was created with, which the report read's "
            "calculated_variables names; request others with POST "
            "/v2/reports/{report_id}/runs/{run_id}/household-calculations. With "
            "include_cliffs, the "
            "simulation service also starts a cliff calculation for each of an "
            "economy "
            "report run's simulation runs that has none, or whose newest one "
            "failed, and the answer's cliffs says how far they have got. A "
            "simulation service that doesn't calculate cliffs per simulation "
            "run refuses include_cliffs: true with 422 and starts no run. A "
            "household report or budget window asking for cliffs answers 422 "
            "before anything is asked. A budget window's new run is a "
            "budget-window run with a report run for each year, and "
            "with force each year calculates its simulations again. Answers the "
            "report as stored, with the run the simulation service named (a "
            "budget window's budget-window run), which needn't be its newest. A "
            "simulation service that refuses because a run is pending or "
            "running answers 409 naming that run. Read the report again with "
            "run_id to follow the run. With a user credential (a bearer access "
            "token, or the unauthenticated-user header of a signed-out browser), "
            "the request is recorded for that user, naming the run it ended on "
            "(trigger manual), or each year's report run of a budget window's "
            "run; without one, nothing is recorded."
        ),
    )
    def rerun_report(
        report_id: UUID,
        body: ReportRerunRequest,
        query: ReportRunsQueryDependency,
        _size: Annotated[None, Depends(enforce_report_request_size)],
        requester: Annotated[AccountPrincipal | None, Depends(optional_user)],
    ) -> ReportDetailResponse | JSONResponse:
        def rerun() -> ReportDetailResponse | JSONResponse:
            return _rerun_report(
                service_factory(),
                country_id=query.country_id,
                report_id=report_id,
                body=body,
                requester=requester,
            )

        return _report_operation(rerun)

    @router.get(
        "/reports/{report_id}/runs",
        response_model=ReportRunListResponse,
        responses=RUN_LIST_RESPONSES,
        summary="List a report's runs",
        description=(
            "Lists every run of the report, newest first, whatever its status "
            "and versions, each with the country package and PolicyEngine.py "
            "versions it ran on, beside the versions the Public API runs now. A "
            "run on other versions than those is out of date. An economy or "
            "household report's runs are its report runs (kind economy or "
            "household); a budget window's are its budget-window runs, each "
            "with its years (kind budget_window). Reading starts no run."
        ),
    )
    def list_report_runs(
        report_id: UUID,
        query: ReportRunsQueryDependency,
    ) -> ReportRunListResponse | JSONResponse:
        def read() -> ReportRunListResponse:
            runs = service_factory().list_report_runs(
                country_id=query.country_id, report_id=report_id
            )
            return ReportRunListResponse(result=report_run_list_result(runs))

        return _report_operation(read)


def build_v2_report_router(dependencies: NativeRouteDependencies) -> APIRouter:
    """Build the report routes without opening a connection."""
    router = APIRouter(prefix="/v2", responses=REPORT_ERROR_RESPONSES)
    service_factory = _service_factory(dependencies)
    optional_user = dependencies.optional_user

    @router.post(
        "/reports",
        response_model=ReportDetailResponse,
        status_code=201,
        responses=CREATE_RESPONSES,
        openapi_extra=OPTIONAL_USER_CREDENTIAL,
        summary="Create an economy report, a household report or a budget window",
        description=(
            "Checks that the country has economy reports and stores each named "
            "policy and dynamic, and that the running catalog version has every "
            "parameter they set, then has the simulation service create the "
            "report, its two "
            "simulations and their runs on its default worker's PolicyEngine.py "
            "version, and start the run. With data_source local_area_dataset, "
            "an economy report calculates on the dataset the catalog version "
            "gives local areas, and its result also has each constituency's and "
            "local authority's impact and the codes of those withheld; the "
            "simulation service takes it for uk and its four nations only, on a "
            "release that gives local areas a dataset of their own, and the "
            "Public API answers its refusal with 422. With include_cliffs, the "
            "simulation service also starts a cliff calculation for each of an "
            "economy report's two simulation runs that has none, or whose newest "
            "one failed, and joins one under way. A simulation service that "
            "doesn't calculate cliffs per simulation run refuses include_cliffs: "
            "true with 422 and creates nothing. A household report (kind household) "
            "is checked the same way, except that the country must have "
            "household calculations instead (a household-only country does), "
            "and the household it names must be stored in the country, with a "
            "default year; its simulations each calculate that household in its "
            "default year. A household report may list the variables its runs "
            "calculate (variables), each checked last against the running "
            "catalog version; without a list, its runs calculate every "
            "variable. A budget window (kind budget_window) is checked as an "
            "economy report is; the simulation service creates a budget-window "
            "run with a report run for each year, and starts its years. label "
            "and description are optional and stored nowhere: a report's name and "
            "description are each user's saved report's (/v2/user-reports). "
            "Answers the report as stored, with the run the simulation service "
            "named: its new pending run, or, once the simulation service finds "
            "reports and runs by key, the existing run the request joined, which "
            "needn't be the newest. Read it again with run_id to follow the run. "
            "With a user credential (a bearer access token, or the "
            "unauthenticated-user header of a signed-out browser), the request is "
            "recorded for that user, naming the run it ended on (trigger "
            "initial), or each year's report run of a budget window's run; "
            "without one, nothing is recorded. A created report that cannot be "
            "read back answers 502 with its report_id and run_id, and one whose "
            "run the simulation service failed before answering 503 answers "
            "503 with its report_id."
        ),
    )
    def create_report(
        body: ReportCreateRequest,
        query: ReportCreateQueryDependency,
        _size: Annotated[None, Depends(enforce_report_request_size)],
        requester: Annotated[AccountPrincipal | None, Depends(optional_user)],
    ) -> ReportDetailResponse | JSONResponse:
        if body.country_id != query.country_id:
            return v2_error_response(400, "Body country_id must match query country_id")

        def create() -> ReportDetailResponse | JSONResponse:
            return _create_report(service_factory(), body, requester)

        return _report_operation(create)

    @router.get(
        "/reports",
        response_model=ReportListResponse,
        responses={401: READ_RESPONSES[401], 403: READ_RESPONSES[403]},
        summary="List chosen reports, or find reports by their dataset-independent key",
        description=(
            "Lists the country's reports among the report_id values (at most "
            "25), in the order named and once each, each with the run a read of "
            "it without run_id answers, and each budget window's years, but "
            "without results. With a user credential, each report's label and "
            "description are that user's saved report's, and a report the user "
            "asked to run shows the run of their newest request; without one, "
            "the label is null. Unknown reports and other countries' are left "
            "out. With dataset_independent_key in place of report_id, lists the "
            "same way the country's reports whose dataset_independent_key it "
            "is, newest created first, at most the 25 created last: reports "
            "that differ only in their dataset, such as a national report and "
            "its local-area report (data_source local_area_dataset), and the "
            "same reports on another data release. Give one of the two, never "
            "both."
        ),
        openapi_extra=OPTIONAL_USER_CREDENTIAL,
    )
    def list_reports(
        query: ReportCollectionQueryDependency,
        requester: Annotated[AccountPrincipal | None, Depends(optional_user)],
    ) -> ReportListResponse | JSONResponse:
        def read() -> ReportListResponse | JSONResponse:
            return _list_or_search(service_factory(), query, requester)

        return _report_operation(read)

    @router.get(
        "/reports/{report_id}",
        response_model=ReportDetailResponse,
        responses=READ_RESPONSES,
        openapi_extra=OPTIONAL_USER_CREDENTIAL,
        summary="Read a report",
        description=(
            "Returns the report as the requesting user sees it: its run named by "
            "run_id (404 when it is not one of the report's runs); without "
            "run_id, the run of the user's newest request for one, else its "
            "newest succeeded run that wasn't forced, else its newest run that "
            "wasn't forced, on whatever versions (a forced run is never the "
            "default, and a newer run someone else started is listed by GET "
            "/v2/reports/{report_id}/runs, not shown in its place); the "
            "versions the Public API runs now; and, once that run has succeeded, "
            "its result. Its label and description are the requesting user's "
            "saved report's name and description, null without a user "
            "credential or a saved report. An economy report's run is one report "
            "run and its result today's economy result; its cliffs say how far "
            "the cliff calculations of the run's two simulation runs have got, "
            "whatever the run's status, and the result's cliff_impact holds them "
            "once both have succeeded. A household report's "
            "result is each simulation's calculated household, as "
            "/v2/household-calculations answers one, and a failed run gives each "
            "side's error, and calculated_variables names the variables each "
            "side's run calculates, whatever its status (a side is null when it "
            "calculates every variable); request others with POST "
            "/v2/reports/{report_id}/runs/{run_id}/household-calculations. A "
            "budget window's run is a budget-window run with a "
            "report run per year, and its result today's budget-window format: "
            "each year's budget figures and their totals. With year, a budget "
            "window answers that year as an economy report (kind economy): the "
            "window's definition with that year, the year's report run of the "
            "window run read (by run_id, else as without year), its cliffs, and "
            "once that run has succeeded, the year's full economy result. A year "
            "outside the window answers 404, and year on a report that isn't a "
            "budget window 422. A report with no run, such as one migrated from "
            "v1, answers its definition with no result; reading starts no run."
        ),
    )
    def get_report(
        report_id: UUID,
        query: ReportDetailQueryDependency,
        requester: Annotated[AccountPrincipal | None, Depends(optional_user)],
    ) -> ReportDetailResponse | JSONResponse:
        def read() -> ReportDetailResponse | JSONResponse:
            return _read_report(service_factory(), report_id, query, requester)

        return _report_operation(read)

    _add_report_run_routes(router, service_factory, optional_user)
    return router

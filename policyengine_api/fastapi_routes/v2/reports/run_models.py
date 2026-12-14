"""Strict HTTP models of a v2 report's runs: running it again and listing them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, StrictBool

from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorResponse,
    V2MissingParametersErrorResponse,
    V2UnknownVariablesErrorResponse,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    MACHINE_REQUESTER,
    NOT_RECORDED,
    UNAUTHENTICATED_REQUESTER,
    BudgetWindowRunItem,
    PackageVersionsItem,
    ReportRunItem,
    ReportRunNotRecordedResponse,
    ReportSuccessResponse,
    StrictReportAPIModel,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    error_response,
)
from policyengine_api.services.v2.household_calculations.types import (
    NonEmptyVariableNames,
)
from policyengine_api.services.v2.simulation_service.types import (
    StrictSubmissionModel,
)
from policyengine_api.services.v2.stored_reports.types import ReportRunsKind

if TYPE_CHECKING:
    from policyengine_api.services.v2.stored_reports.types import (
        BudgetWindowRunsRead,
        ReportRunsRead,
        StoredReportRunsRead,
    )


class ReportRerunRequest(StrictSubmissionModel):
    """Run a stored report again on the versions this API is deployed with.

    Without ``force`` (``{}``), each side reuses a run of its own simulation
    that succeeded on those versions; with it, both simulations are
    calculated again. A household report's sides are always calculated
    again. The new run is kept beside every earlier one. ``include_cliffs``
    also starts a cliff calculation for each of the run's two simulation
    runs that has none, or whose newest one failed, and joins one under way;
    the report's ``cliffs`` then says how far they have got. Only an
    economy report has cliffs: a household report or budget window asking
    for them is refused with 422. A simulation service that doesn't
    calculate cliffs per simulation run refuses ``include_cliffs: true`` with
    422 and starts no run. ``variables`` lists the variables a household
    report's new runs calculate, as a new household report lists them: 1 to
    10,000 distinct names of 1 to 255 characters, each a variable of the
    running catalog version. Null, or omitted, calculates every variable.
    Any other report listing variables is refused with 422.
    """

    force: StrictBool = False
    include_cliffs: StrictBool = False
    variables: NonEmptyVariableNames | None = None


class ReportRunListResult(StrictReportAPIModel):
    """An economy or household report's runs in ``items``, newest first.

    They are listed whatever their status, and ``kind`` is the report's.

    Each run names the country package and PolicyEngine.py versions it ran
    on; ``current_versions`` are those the Public API runs now, so a run on
    other versions is out of date.
    """

    report_id: UUID
    kind: ReportRunsKind
    items: list[ReportRunItem]
    current_versions: PackageVersionsItem

    @classmethod
    def from_read(cls, read: ReportRunsRead) -> ReportRunListResult:
        """Build the list from the service's read of the report's runs."""
        return cls(
            report_id=read.report_id,
            kind=read.kind,
            items=[ReportRunItem.model_validate(run) for run in read.runs],
            current_versions=PackageVersionsItem.model_validate(read.current_versions),
        )


class BudgetWindowRunListResult(StrictReportAPIModel):
    """A budget window's runs in ``items``, newest first, each with its years.

    Each budget-window run names the country package and PolicyEngine.py
    versions its years ran on; ``current_versions`` are those the Public API
    runs now, so a run on other versions is out of date.
    """

    report_id: UUID
    kind: Literal["budget_window"]
    items: list[BudgetWindowRunItem]
    current_versions: PackageVersionsItem

    @classmethod
    def from_read(cls, read: BudgetWindowRunsRead) -> BudgetWindowRunListResult:
        """Build the list from the service's read of the window's runs."""
        return cls(
            report_id=read.report_id,
            kind=read.kind,
            items=[BudgetWindowRunItem.model_validate(run) for run in read.runs],
            current_versions=PackageVersionsItem.model_validate(read.current_versions),
        )


# A report's runs, as the list of its kind; ``kind`` says which.
StoredReportRunListResult = Annotated[
    ReportRunListResult | BudgetWindowRunListResult, Field(discriminator="kind")
]


def report_run_list_result(
    read: StoredReportRunsRead,
) -> ReportRunListResult | BudgetWindowRunListResult:
    """Build the run list of the report's kind from the service's read."""
    if read.kind == "budget_window":
        return BudgetWindowRunListResult.from_read(read)
    return ReportRunListResult.from_read(read)


class ReportRunListResponse(ReportSuccessResponse[StoredReportRunListResult]):
    """Success response holding a report's runs; ``result.kind`` says which list."""


class ReportRerunConflictResponse(V2ErrorResponse):
    """The 409 answer when the simulation service will not run the report again now.

    The message gives the service's code and reason: ``run_in_progress``,
    when the report has a run pending or running, which ``run_id`` names, or
    ``rerun_not_supported`` for a report it does not run again, such as one
    whose simulation, region or dataset is gone, or a kind it does not run
    again yet. ``run_id`` is null when the service named no run.
    """

    run_id: UUID | None


class RerunReportUnreadableResponse(V2ErrorResponse):
    """The 502 answer when the run a re-run started cannot be answered.

    Either the report cannot be read back with the run ``run_id``, which the
    caller then reads with ``GET /v2/reports/{report_id}?run_id={run_id}``,
    or a budget window's answer named no budget-window run, when ``run_id``
    is null and the caller finds the run in ``GET
    /v2/reports/{report_id}/runs``. Either way the run exists, so the caller
    doesn't run the report again.
    """

    report_id: UUID
    run_id: UUID | None


NOT_FOUND = "No report has this ID in this country."
RUN_LIST_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: error_response(NOT_FOUND),
}
RERUN_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: error_response(
        f"{UNAUTHENTICATED_REQUESTER} Or the request forces a re-run without a "
        "user credential: only an admin user may force one."
    ),
    403: error_response(
        f"{MACHINE_REQUESTER} Or the request forces a re-run, and its user is "
        "not an admin: only an admin user may force one."
    ),
    404: error_response(
        f"{NOT_FOUND} Or a policy a simulation of the report names is no longer "
        "stored in the country."
    ),
    409: {
        "model": ReportRerunConflictResponse,
        "description": (
            "The simulation service will not run the report again now, and "
            "started nothing: the report has a run pending or running "
            "(run_in_progress), which run_id names, or it is one the service "
            "does not run again, or of a kind it does not run again yet "
            "(rerun_not_supported)."
        ),
    },
    413: error_response("The request body exceeds 1 MiB."),
    422: {
        "model": V2MissingParametersErrorResponse
        | V2UnknownVariablesErrorResponse
        | V2ErrorResponse,
        "description": (
            "The request does not match the schema (such as an empty list of "
            "variables, or one naming a variable twice); a household report or "
            "budget window asks for cliffs (include_cliffs), which only an "
            "economy report has; an economy report or budget window lists "
            "variables, which only a household report takes; a household "
            "report lists variables the running catalog version does not have "
            "(code unknown_variables, which names them); a simulation service "
            "that doesn't calculate cliffs per simulation run refuses "
            "include_cliffs: true; the country has no economy "
            "reports, or no household calculations for a household report; a "
            "policy of the report's simulations sets "
            "parameters the running catalog version does not have (code "
            "missing_parameters, which names them), where a dynamic that does is "
            "the simulation service's 422 instead; or the simulation service "
            "cannot run the report as stored: its 422, or its 400 for a region, "
            "dataset or dynamic the report names that the current catalog version "
            "does not have, with its code and reason."
        ),
    },
    502: {
        "model": V2ErrorResponse | RerunReportUnreadableResponse,
        "description": (
            "The simulation service may have started a new run, but its answer "
            "does not say so: its answer was lost, a proxy answered in its place, "
            "it failed (500), or it answered in a shape or status the Public API "
            "does not expect. The message asks the caller to read the report to "
            "see whether it has a new run before running it again; while that "
            "run is pending or running, running it again answers 409. Or it "
            "started the run, but the report cannot be read back: the answer "
            "gives its report_id and run_id, to read with GET "
            "/v2/reports/{report_id}?run_id={run_id}. Or it started a budget "
            "window's run, but its answer named no budget-window run: run_id "
            "is null, and the message points to GET "
            "/v2/reports/{report_id}/runs."
        ),
    },
    503: {
        "model": V2ErrorResponse | ReportRunNotRecordedResponse,
        "description": (
            "The simulation service started nothing that runs: it cannot be reached "
            "or is not configured; it answered a readable 503, and the message gives "
            "its status and code, and names the new run it failed when Modal refused "
            "the run's call; it answered a 400 about its own state rather than a row "
            "the report names (such as no worker for the PolicyEngine.py version API "
            "v1 is deployed with), and the message gives its code and reason; it "
            "answered 400, "
            "409 or 422 in a shape the Public API cannot read; or it answered 401, "
            "403, 404, 405, 413 or 429, which it sends before writing anything. Or "
            "the v2 database, or the catalog the policies are checked against, "
            f"cannot be read. {NOT_RECORDED}"
        ),
    },
}

"""Strict HTTP response models for v2 reports."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from policyengine_api.fastapi_routes.v2.errors_support import (
    V2ErrorResponse,
    V2MissingParametersErrorResponse,
    V2UnknownVariablesErrorResponse,
)
from policyengine_api.fastapi_routes.v2.household_calculations.response_models import (
    HouseholdCalculationOutputItem,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    error_response,
)
from policyengine_api.services.v2.simulation_service.types import ReportDataSource
from policyengine_api.services.v2.stored_reports.budget_window_results.types import (
    BudgetWindowResult,
)
from policyengine_api.services.v2.stored_reports.economy_results.types import (
    EconomyResult,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.stored_reports.types import (
        BudgetWindowReportRead,
        BudgetWindowReportSummaryRead,
        HouseholdReportRead,
        HouseholdReportSummaryRead,
        ReportRead,
        ReportSummaryRead,
        StoredReportRead,
        StoredReportSummaryRead,
    )


class StrictReportAPIModel(BaseModel):
    """Strict response base that converts the service's dataclass reads."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class PackageVersionsItem(StrictReportAPIModel):
    """A country package version and the PolicyEngine.py version beside it."""

    country_package_version: str
    policyengine_version: str


class ReportRunItem(StrictReportAPIModel):
    """One calculation of a report, on one country package and .py version.

    ``status`` is ``pending``, ``running``, ``succeeded`` or ``failed``, and
    ``error_message`` says why a failed run failed.
    """

    id: UUID
    status: Literal["pending", "running", "succeeded", "failed"]
    country_package_version: str
    policyengine_version: str
    baseline_simulation_run_id: UUID
    reform_simulation_run_id: UUID | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ReportSimulationItem(StrictReportAPIModel):
    """A simulation a report compares; a null policy or dynamic is current law."""

    id: UUID
    policy_id: UUID | None
    dynamic_id: UUID | None


class ReportDefinitionItem(StrictReportAPIModel):
    """What every report item gives: its definition and the current versions.

    ``label`` and ``description`` are the requesting user's saved report's
    name and description, null without a user credential or a saved report:
    a report the simulation service shares between requests records no one
    caller's. ``current_versions`` are the versions the Public API runs now,
    so a run on other versions is out of date. ``options`` are the options
    the report was created with. ``dataset_independent_key`` is the
    simulation service's key for the report's definition without its
    dataset, which a national report shares with its local-area report: find
    reports by it with ``GET /v2/reports?dataset_independent_key=``. It is
    null for a report stored before the keys.
    """

    id: UUID
    country_id: str
    label: str | None
    description: str | None
    dataset_independent_key: str | None
    year: int | None
    baseline_simulation: ReportSimulationItem | None
    reform_simulation: ReportSimulationItem | None
    options: dict[str, JsonValue]
    created_at: datetime
    current_versions: PackageVersionsItem


class ReportSummaryItem(ReportDefinitionItem):
    """An economy report comparing a baseline and a reform simulation.

    Both simulations use the region and dataset named. ``data_source`` is
    ``local_area_dataset`` for a local-area report: a UK-wide or nation
    report on the dataset the catalog version gives local areas, whose
    result also has each constituency's and local authority's impact and the
    codes of those withheld. A request with that data_source creates one,
    but the request's field isn't stored: the read derives it from the
    report's region and dataset. It is null for every other report.
    ``run`` is the run the read answers: the one it names, else the
    requesting user's newest recorded run, else the newest succeeded run
    that wasn't forced, else the newest run that wasn't forced, whatever its
    versions. ``status`` is that run's, or ``not_run`` without one.
    """

    kind: Literal["economy"]
    region_code: str | None
    dataset_name: str | None
    data_source: ReportDataSource | None
    status: Literal["not_run", "pending", "running", "succeeded", "failed"]
    run: ReportRunItem | None

    @classmethod
    def from_summary(cls, read: ReportSummaryRead) -> ReportSummaryItem:
        """Build the summary from the service's read, without a result."""
        return cls.model_validate(read)


# How far a side's cliff calculation has got.
CliffCalculationStatus = Literal[
    "not_calculated", "pending", "running", "succeeded", "failed"
]


class CliffCalculationItem(StrictReportAPIModel):
    """How far one side's cliff calculation of its simulation run has got.

    ``status`` is ``not_calculated`` while the simulation run has no cliff
    calculation, ``pending`` or ``running`` while one is under way,
    ``succeeded`` once it has its result, and ``failed`` once its newest
    calculation failed and none is under way; ``error_message`` then says
    why, and is null otherwise.
    """

    status: CliffCalculationStatus
    error_message: str | None


class ReportCliffsItem(StrictReportAPIModel):
    """How far the cliff calculations of the run read's two simulation runs have got.

    A simulation run's cliffs are calculated apart from it, once, when a
    create or re-run asks with ``include_cliffs``, and every report naming
    the run shares them. ``status`` is ``succeeded`` once both sides are;
    otherwise ``failed`` when either side is, else ``not_calculated`` when
    either side is, else ``running`` when either side is, else ``pending``.
    Running the report again with ``include_cliffs`` on the current versions
    starts a new calculation for each side that is ``not_calculated`` or
    ``failed``, and joins one under way; a run on older versions is not run
    again, so its re-run answers another run, with that run's ``cliffs``. A
    report naming one simulation run on both sides gives its calculation for
    each. A simulation service that doesn't calculate cliffs per simulation
    run starts none, so a side with no calculation stays ``not_calculated``,
    and it refuses ``include_cliffs: true`` with 422.
    """

    status: CliffCalculationStatus
    baseline: CliffCalculationItem
    reform: CliffCalculationItem


class ReportItem(ReportSummaryItem):
    """An economy report with its run's result.

    ``result`` is the single-year economy result, in the format the app reads
    today, once the run read has succeeded, and null otherwise. Its
    ``cliff_impact`` is the two simulation runs' cliff results once ``cliffs``
    is ``succeeded``, and null otherwise. ``cliffs`` says how far their cliff
    calculations have got, whatever the run's status, and is null for a
    report with no run.

    A read with ``year`` answers one year of a budget window as this item:
    ``id`` and the definition are the window's, with that ``year``, and
    ``run`` is that year's report run of the budget-window run read (the one
    ``run_id`` names, else the one a read without ``year`` reads), so
    ``run.id`` is never a budget-window run's ID. ``cliffs`` are that year's
    simulation runs': a budget window never starts cliff calculations, so
    each side is ``not_calculated`` unless a single-year report sharing those
    simulation runs started them. ``status`` is ``not_run`` only when the
    window has no run.
    """

    result: EconomyResult | None
    cliffs: ReportCliffsItem | None

    @classmethod
    def from_read(cls, read: ReportRead) -> ReportItem:
        """Build the item from the service's read, with its result."""
        return cls.model_validate(read)


class HouseholdReportSummaryItem(ReportDefinitionItem):
    """A household report: one stored household under a baseline and a reform.

    Both simulations calculate the household ``household_id`` in its default
    year, ``year``; ``reform_simulation`` is null for a report of the
    baseline alone. ``run`` is the run the read answers, chosen as for an
    economy report, naming each simulation's run; ``status`` is that run's,
    or ``not_run`` without one.
    """

    kind: Literal["household"]
    household_id: UUID
    status: Literal["not_run", "pending", "running", "succeeded", "failed"]
    run: ReportRunItem | None

    @classmethod
    def from_summary(
        cls, read: HouseholdReportSummaryRead
    ) -> HouseholdReportSummaryItem:
        """Build the summary from the service's read, without a result."""
        return cls.model_validate(read)


class HouseholdReportResultItem(StrictReportAPIModel):
    """Each simulation's calculated household.

    Each is the stored household with every value its calculation filled in,
    as ``/v2/household-calculations`` answers one. ``reform`` is null for a
    report of the baseline alone.
    """

    baseline: HouseholdCalculationOutputItem
    reform: HouseholdCalculationOutputItem | None


class HouseholdReportSideFailureItem(StrictReportAPIModel):
    """The household function's error for one side's calculation.

    ``code`` is its error code, such as ``invalid_inputs``, with
    ``input_errors`` naming each input the country model does not recognize
    and ``spm_error`` an SPM error.
    """

    code: str
    message: str
    input_errors: list[dict[str, JsonValue]]
    spm_error: dict[str, JsonValue] | None


class HouseholdReportFailureItem(StrictReportAPIModel):
    """Why each side of a failed run failed, as the household function said.

    A side is null when it succeeded, or failed without the household
    function's error, as a run Modal refused does; the run's
    ``error_message`` still says why it failed. ``reform`` is also null for
    a report of the baseline alone.
    """

    baseline: HouseholdReportSideFailureItem | None
    reform: HouseholdReportSideFailureItem | None


class CalculatedVariablesItem(StrictReportAPIModel):
    """The variables each side's simulation run calculates, sorted.

    A side is null when its run calculates every variable: one created before
    a household report could list variables, or by a request that listed
    none. ``reform`` is also null for a report of the baseline alone. A view
    that reads a variable a side doesn't list asks for it as an extra
    calculation of the run
    (``POST /v2/reports/{report_id}/runs/{run_id}/household-calculations``).
    """

    baseline: list[str] | None
    reform: list[str] | None


class HouseholdReportItem(HouseholdReportSummaryItem):
    """A household report with its run's outcome.

    ``result`` holds the calculated households once the run read has
    succeeded, and ``failure`` each side's error once it has failed; each is
    null otherwise. ``calculated_variables`` names the variables each side's
    run calculates, whatever its status, and is null for a report with no
    run.
    """

    result: HouseholdReportResultItem | None
    failure: HouseholdReportFailureItem | None
    calculated_variables: CalculatedVariablesItem | None

    @classmethod
    def from_read(cls, read: HouseholdReportRead) -> HouseholdReportItem:
        """Build the item from the service's read, with its result."""
        return cls.model_validate(read)


class BudgetWindowYearItem(ReportRunItem):
    """One year of a budget-window run: the report run calculating that year.

    Its fields are a report run's, as ``ReportRunItem`` describes them; its
    simulation runs are that year's own. A year still waiting to start is
    ``pending``, and one the window failed before it started is ``failed``,
    its ``error_message`` saying so.
    """

    year: int


class BudgetWindowRunItem(StrictReportAPIModel):
    """One calculation of a budget window: a report run per year, in year order.

    ``status`` is ``pending`` until a year starts running, ``running`` while
    its years run, ``failed`` once a year has failed, with ``error_message``
    saying which, and ``succeeded`` once every year has. ``recalculate`` says
    whether its years calculate their simulations again rather than reusing
    successful runs.
    ``country_package_version`` and ``policyengine_version`` are the versions
    its years run on, null for a run with no year.
    """

    id: UUID
    status: Literal["pending", "running", "succeeded", "failed"]
    recalculate: bool
    country_package_version: str | None
    policyengine_version: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    years: list[BudgetWindowYearItem]


class BudgetWindowReportSummaryItem(StrictReportAPIModel):
    """A budget window: a baseline and a reform policy compared in each year.

    The window is ``budget_window_size`` years from ``year``, in the region
    and dataset named. ``baseline_simulation`` and ``reform_simulation`` are
    the first year's; each year's run names that year's own simulation runs.
    ``run`` is the budget-window run the read answers, chosen as for an
    economy report (a recalculated window run is a forced one), with its
    years; ``status`` is that run's, or ``not_run`` without one.
    ``current_versions`` are the versions the Public API runs now, so a run
    on other versions is out of date. ``options`` are the options the report
    was created with. ``label`` and ``description`` are the requesting user's
    saved report's, null otherwise. ``dataset_independent_key`` is as
    ``ReportDefinitionItem`` describes it.
    """

    id: UUID
    country_id: str
    kind: Literal["budget_window"]
    label: str | None
    description: str | None
    dataset_independent_key: str | None
    year: int | None
    budget_window_size: int
    region_code: str | None
    dataset_name: str | None
    baseline_simulation: ReportSimulationItem | None
    reform_simulation: ReportSimulationItem | None
    options: dict[str, JsonValue]
    created_at: datetime
    status: Literal["not_run", "pending", "running", "succeeded", "failed"]
    run: BudgetWindowRunItem | None
    current_versions: PackageVersionsItem

    @classmethod
    def from_summary(
        cls, read: BudgetWindowReportSummaryRead
    ) -> BudgetWindowReportSummaryItem:
        """Build the summary from the service's read, without a result."""
        return cls.model_validate(read)


class BudgetWindowReportItem(BudgetWindowReportSummaryItem):
    """A budget window with its run's result.

    ``result`` is the budget-window result, in the format the app reads
    today: each year's budget figures, in year order, and their totals. It is
    there once the run read has succeeded, and null otherwise.
    """

    result: BudgetWindowResult | None

    @classmethod
    def from_read(cls, read: BudgetWindowReportRead) -> BudgetWindowReportItem:
        """Build the item from the service's read, with its result."""
        return cls.model_validate(read)


def report_item(
    read: StoredReportRead,
) -> ReportItem | HouseholdReportItem | BudgetWindowReportItem:
    """Build the item of the report's kind from the service's read."""
    if read.kind == "household":
        return HouseholdReportItem.from_read(read)
    if read.kind == "budget_window":
        return BudgetWindowReportItem.from_read(read)
    return ReportItem.from_read(read)


def report_summary_item(
    read: StoredReportSummaryRead,
) -> ReportSummaryItem | HouseholdReportSummaryItem | BudgetWindowReportSummaryItem:
    """Build the summary of the report's kind from the service's read."""
    if read.kind == "household":
        return HouseholdReportSummaryItem.from_summary(read)
    if read.kind == "budget_window":
        return BudgetWindowReportSummaryItem.from_summary(read)
    return ReportSummaryItem.from_summary(read)


class ReportDetailResult(StrictReportAPIModel):
    """Result holding one report in ``item``; its ``kind`` says which model it is."""

    item: Annotated[
        ReportItem | HouseholdReportItem | BudgetWindowReportItem,
        Field(discriminator="kind"),
    ]


class ReportListResult(StrictReportAPIModel):
    """The listed reports in ``items``, without results.

    Reports chosen by ``report_id`` are in the order named; reports found by
    ``dataset_independent_key`` are newest created first.
    """

    items: list[
        Annotated[
            ReportSummaryItem
            | HouseholdReportSummaryItem
            | BudgetWindowReportSummaryItem,
            Field(discriminator="kind"),
        ]
    ]


ResultT = TypeVar("ResultT")


class ReportSuccessResponse(StrictReportAPIModel, Generic[ResultT]):
    """Success envelope: ``status`` "ok", a null ``message`` and the ``result``."""

    status: Literal["ok"] = "ok"
    message: None = None
    result: ResultT


class ReportDetailResponse(ReportSuccessResponse[ReportDetailResult]):
    """Success response holding one report."""


class ReportListResponse(ReportSuccessResponse[ReportListResult]):
    """Success response holding the listed reports."""


class CreatedReportUnreadableResponse(V2ErrorResponse):
    """The 502 answer when the created report cannot be read back.

    The simulation service created ``report_id`` with the run ``run_id`` (a
    report run, or a budget window's budget-window run), so the caller reads
    it with ``GET /v2/reports/{report_id}?run_id={run_id}`` rather than
    submitting it again.
    """

    report_id: UUID
    run_id: UUID


class UnavailableAfterReportCreatedResponse(V2ErrorResponse):
    """The 503 answer when the simulation service failed a new report's run.

    The message gives the service's status and code. ``report_id`` names the
    report, which ``GET /v2/reports/{report_id}`` reads with its failed run.
    """

    report_id: UUID


class ReportRunNotRecordedResponse(V2ErrorResponse):
    """The 503 answer when a user's request for a run could not be recorded.

    The simulation service created or joined the run ``run_id`` of
    ``report_id`` (a report run, or a budget window's budget-window run), so
    the caller reads it with ``GET /v2/reports/{report_id}?run_id={run_id}``.
    Sending the request again records it, once the simulation service finds
    runs by key, since the request then ends on the same run.
    """

    report_id: UUID
    run_id: UUID


UNAUTHENTICATED_REQUESTER = (
    "The request sent a user credential that is not valid: a bearer access "
    "token that is invalid, or an unauthenticated-user header that is not a "
    "canonical UUID or names a signed-in user. Nothing was started."
)
MACHINE_REQUESTER = (
    "A server forwarded a machine client's token as the user's: these routes "
    "record requests for users only. Nothing was started."
)
NOT_RECORDED = (
    "Or the simulation service started the run, but the user's request for it "
    "could not be recorded: the answer gives its report_id and run_id, to read "
    "with GET /v2/reports/{report_id}?run_id={run_id}."
)


# Every report route can answer these.
REPORT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: error_response("The request does not match the schema."),
    500: error_response("The operation could not be completed."),
    503: error_response("The v2 database or the simulation service is unavailable."),
}
READ_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: error_response(
        "The request sent a user credential that is not valid: a bearer access "
        "token that is invalid, or an unauthenticated-user header that is not a "
        "canonical UUID or names a signed-in user."
    ),
    403: error_response(
        "A server forwarded a machine client's token as the user's: reports are "
        "read as users see them."
    ),
    404: error_response(
        "No report has this ID in this country, run_id is not one of the "
        "report's runs (a budget window's budget-window runs; any other "
        "report's own report runs), or year is not a year of the report's "
        "budget window."
    ),
    422: error_response(
        "The request does not match the schema, or it names a year of a report "
        "that isn't a budget window."
    ),
    500: error_response(
        "The run read succeeded but its stored result cannot be read (for a "
        "household report, a simulation run's calculated household; for a "
        "budget window, a year has no succeeded run or no budget figures); for "
        "a read of one year of a budget window, the window run read has no run "
        "for that year; or the operation could not be completed."
    ),
}
CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: error_response("The body and query name different countries."),
    401: error_response(UNAUTHENTICATED_REQUESTER),
    403: error_response(MACHINE_REQUESTER),
    404: error_response(
        "A policy or dynamic the report names, or a household report's "
        "household, is not stored in the country."
    ),
    413: error_response("The request body exceeds 1 MiB."),
    422: {
        "model": V2MissingParametersErrorResponse
        | V2UnknownVariablesErrorResponse
        | V2ErrorResponse,
        "description": (
            "The request does not match the schema (such as a budget window of "
            "fewer than 1 or more than 75 years, or one ending after 2200, or "
            "a household report's empty list of variables, or one naming a "
            "variable twice); the "
            "country has no economy reports (such as a household-only country), "
            "for an economy report or budget window, or no household "
            "calculations, for a household report; a household "
            "report's household has no default year, or has other text for a "
            "number; a policy or dynamic the "
            "report names sets parameters the running catalog version does not "
            "have (code missing_parameters, which names them; the policies are "
            "checked before the dynamics, the baseline's first); a household "
            "report lists variables the running catalog version does not have "
            "(code unknown_variables, which names them; checked after the "
            "dynamics); or the simulation service cannot run the report: its "
            "422, or its 400 for a region, dynamic or dataset it does not have. The "
            "message says which; for the simulation service's refusal, it gives "
            "the service's code, when it gave one, and its reason, but not its "
            "status. A simulation service that doesn't calculate cliffs per "
            "simulation run answers that 422 for include_cliffs: true."
        ),
    },
    502: {
        "model": V2ErrorResponse | CreatedReportUnreadableResponse,
        "description": (
            "The simulation service may have created the report, but its answer does "
            "not say so. The answer was lost after the request may have reached it, or "
            "a proxy in front of it answered 502 or 504 in its place: the message says "
            "the service may have received the request, but its answer was lost. Or it "
            "failed (500), answered 503 in a shape the Public API cannot read or "
            "naming only another record, or answered a status the Public API does not "
            "expect, which its route may answer after writing rows: the message says "
            "it may have created the report, but failed, with its status and code but "
            "not its reason. Either message asks the caller to submit the report "
            "again, which creates a second report if the first request went through. "
            "Or it created the report, but its answer cannot be read. Or it created "
            "the report, but the report cannot be read back: the answer gives its "
            "report_id and run_id, to read with GET "
            "/v2/reports/{report_id}?run_id={run_id} rather than submitting it "
            "again."
        ),
    },
    503: {
        "model": V2ErrorResponse
        | UnavailableAfterReportCreatedResponse
        | ReportRunNotRecordedResponse,
        "description": (
            "The simulation service created nothing: it cannot be reached or is not "
            "configured; it answered a readable 503 naming no record, and the message "
            "gives its status and code; it answered a 400 for anything but a missing "
            "region, dynamic or region dataset (such as no worker for the "
            "PolicyEngine.py version API v1 is deployed with), and the message gives "
            "its code and reason; it "
            "answered 400 or 422 in a shape API v1 cannot read; or it answered "
            "401, 403, 404, 405, 413 or 429, which are sent before its route runs. Or "
            "the v2 database, or the catalog the policies are checked against, cannot "
            "be read. Or the service created the report, then "
            "Modal refused the run's call and the service failed the run: its 503 "
            "named the report, with its status and code, and the answer gives its "
            f"report_id. {NOT_RECORDED}"
        ),
    },
}

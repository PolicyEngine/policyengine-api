"""The MCP server's eight read tools.

Each tool first refuses anyone but an admin (:func:`mcp_admin_principal`),
then reads through the same services the matching ``/v2/`` routes call, as
the person the token names, and maps their failures with the same error
mappers. A route's error response becomes a tool error with its message: an
MCP result with ``isError`` true. A record that doesn't exist, or belongs to
someone else, is a tool error naming the ID asked for.

No tool takes a .py version: the catalog tools read the version API v1 runs,
and ``read_saved_report`` answers the .py version its run ran on.

The tools are plain functions: the SDK runs each in a worker thread, with the
request's context, so the blocking service calls don't hold up the server.
"""

from __future__ import annotations

import json
import math
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID  # noqa: TC003  # the SDK reads the tools' annotations

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse

from policyengine_api.fastapi_routes.dependencies import (
    _default_v2_household_service_factory,
    _default_v2_policy_service_factory,
    _default_v2_stored_report_service_factory,
    _default_v2_user_household_service_factory,
    _default_v2_user_policy_service_factory,
    _default_v2_user_report_service_factory,
)
from policyengine_api.fastapi_routes.v2.errors_support import run_v2_operation
from policyengine_api.fastapi_routes.v2.households.routes import (
    HOUSEHOLD_ERROR_MAPPINGS,
)
from policyengine_api.fastapi_routes.v2.mcp.token_support import mcp_admin_principal
from policyengine_api.fastapi_routes.v2.mcp.tool_models import (
    TOOL_PAGE_SIZE,
    AreaCounts,
    CountryArgument,
    HouseholdReportOutcome,
    HouseholdValue,
    OffsetArgument,
    ParameterSearchPage,
    ReformParameterValue,
    ReportRunSummary,
    SavedHouseholdDetail,
    SavedHouseholdPage,
    SavedHouseholdSummary,
    SavedReformDetail,
    SavedReformPage,
    SavedReformSummary,
    SavedReportDetail,
    SavedReportPage,
    SavedReportSummary,
    SearchTextArgument,
    VariableSearchPage,
)
from policyengine_api.fastapi_routes.v2.metadata.route_support import (
    run_metadata_read,
)
from policyengine_api.fastapi_routes.v2.policies.routes import POLICY_ERROR_MAPPINGS
from policyengine_api.fastapi_routes.v2.report_creation_support import (
    REPORT_ERROR_MAPPINGS,
    REPORT_REFUSALS,
)
from policyengine_api.fastapi_routes.v2.reports.response_models import (
    BudgetWindowReportItem,
    HouseholdReportItem,
    ReportItem,
    report_item,
)
from policyengine_api.fastapi_routes.v2.simulation_resources_support import (
    simulation_resource_operation,
)
from policyengine_api.fastapi_routes.v2.user_resources_support import (
    user_resource_operation,
)
from policyengine_api.services.v2.metadata.types import ParameterFilter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from mcp.server.mcpserver import MCPServer
    from pydantic import JsonValue

    from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
    from policyengine_api.fastapi_routes.v2.mcp.token_support import McpSettings
    from policyengine_api.services.v2.identity.types import UserPrincipal
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead
    from policyengine_api.services.v2.user_households.types import UserHouseholdRead
    from policyengine_api.services.v2.user_policies.types import UserPolicyRead
    from policyengine_api.services.v2.user_reports.types import UserReportRead

ResultT = TypeVar("ResultT")

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
NET_INCOME_VARIABLE = "household_net_income"
# Economy result fields too long for a tool answer; read_saved_report counts them.
AREA_LIST_FIELDS = (
    "constituency_impact",
    "local_authority_impact",
    "congressional_district_impact",
)
REQUEST_FAILED_MESSAGE = "The request failed"
# Calculated values that differ by less than this are the same value.
VALUE_TOLERANCE = 1e-6

HouseholdValueKey = tuple[str, str, str, str]


def _response_message(response: JSONResponse) -> str:
    """Return the ``message`` of an API v2 error response."""
    try:
        body = json.loads(bytes(response.body))
    except ValueError:
        return REQUEST_FAILED_MESSAGE
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) and message else REQUEST_FAILED_MESSAGE


def _tool_error(response: JSONResponse, *, not_found: str | None = None) -> ToolError:
    """Return the tool error for a route's error response.

    A 404 becomes ``not_found`` when given, so the error names the ID the
    tool was asked for, whether the record is missing or someone else's.
    """
    if response.status_code == HTTPStatus.NOT_FOUND and not_found is not None:
        return ToolError(not_found)
    return ToolError(_response_message(response))


def _tool_result(
    result: ResultT | JSONResponse, *, not_found: str | None = None
) -> ResultT:
    """Return ``result``, or raise the tool error for a route's error response."""
    if isinstance(result, JSONResponse):
        raise _tool_error(result, not_found=not_found)
    return result


def _next_offset(offset: int, item_count: int, *, has_more: bool) -> int | None:
    return offset + item_count if has_more else None


def _report_link(settings: McpSettings, association: UserReportRead) -> str:
    """Return the report page's link, which names the user-report association."""
    return f"{settings.app_url}/{association.country_id}/report/{association.id}"


def _household_link(settings: McpSettings, association: UserHouseholdRead) -> str:
    """Return the household page's link, which names the user-household association."""
    return f"{settings.app_url}/{association.country_id}/households/{association.id}"


def _report_summary(
    settings: McpSettings, association: UserReportRead
) -> SavedReportSummary:
    return SavedReportSummary(
        id=association.id,
        name=association.name,
        description=association.description,
        report_id=association.report_id,
        budget_window_years=association.budget_window_years,
        current_run_id=association.current_run_id,
        last_run_at=association.last_run_at,
        archived=association.archived,
        created_at=association.created_at,
        older_system=association.report_id is None,
        link=_report_link(settings, association),
    )


def _reform_summary(association: UserPolicyRead) -> SavedReformSummary:
    return SavedReformSummary(
        id=association.id,
        name=association.name,
        description=association.description,
        policy_id=association.policy_id,
        archived=association.archived,
        created_at=association.created_at,
        older_system=association.policy_id is None,
    )


def _household_summary(
    settings: McpSettings, association: UserHouseholdRead
) -> SavedHouseholdSummary:
    return SavedHouseholdSummary(
        id=association.id,
        name=association.name,
        description=association.description,
        household_id=association.household_id,
        archived=association.archived,
        created_at=association.created_at,
        older_system=association.household_id is None,
        link=_household_link(settings, association),
    )


def _situation_values(household: Mapping[str, Any]) -> dict[HouseholdValueKey, Any]:
    """Return each value of a calculated household, by group, member, variable, period.

    A calculated household is in the situation shape: each collection maps
    its members' names to their variables, and each variable maps periods to
    values. Anything else, such as a group's ``members`` list, is skipped.
    """
    values: dict[HouseholdValueKey, Any] = {}
    for group, members in household.items():
        if not isinstance(members, dict):
            continue
        for member, variables in members.items():
            if not isinstance(variables, dict):
                continue
            for variable, periods in variables.items():
                if not isinstance(periods, dict):
                    continue
                for period, value in periods.items():
                    values[(group, member, variable, str(period))] = value
    return values


def _same_value(baseline: object, reform: object) -> bool:
    numbers = (int, float)
    if (
        isinstance(baseline, numbers)
        and isinstance(reform, numbers)
        and not isinstance(baseline, bool)
        and not isinstance(reform, bool)
    ):
        return math.isclose(baseline, reform, rel_tol=0, abs_tol=VALUE_TOLERANCE)
    return baseline == reform


def household_report_outcome(
    baseline: Mapping[str, Any], reform: Mapping[str, Any] | None
) -> HouseholdReportOutcome:
    """Return each side's net income and each value the reform changes.

    ``reform`` is None for a report of the baseline alone, which changes
    nothing. Values are listed by group, member, variable and period.
    """
    baseline_values = _situation_values(baseline)
    reform_values = {} if reform is None else _situation_values(reform)

    def entry(key: HouseholdValueKey) -> HouseholdValue:
        group, member, variable, period = key
        return HouseholdValue(
            group=group,
            member=member,
            variable=variable,
            period=period,
            baseline=baseline_values.get(key),
            reform=reform_values.get(key),
        )

    keys = sorted(baseline_values.keys() | reform_values.keys())
    net_income = [entry(key) for key in keys if key[2] == NET_INCOME_VARIABLE]
    changed = (
        []
        if reform is None
        else [
            entry(key)
            for key in keys
            if not _same_value(baseline_values.get(key), reform_values.get(key))
        ]
    )
    return HouseholdReportOutcome(
        household_net_income=net_income, changed_values=changed
    )


def _area_count(result: dict[str, JsonValue], field: str) -> int:
    areas = result.pop(field, None)
    if isinstance(areas, dict):
        # The congressional districts sit in their own object's list.
        areas = areas.get("districts")
    return len(areas) if isinstance(areas, list) else 0


def report_detail(
    summary: SavedReportSummary,
    item: ReportItem | HouseholdReportItem | BudgetWindowReportItem,
) -> SavedReportDetail:
    """Return the saved report with its run's result, in the tool's shape."""
    run = (
        None
        if item.run is None
        else ReportRunSummary(
            id=item.run.id,
            status=item.run.status,
            policyengine_version=item.run.policyengine_version,
        )
    )
    result: dict[str, JsonValue] | None = None
    area_counts: AreaCounts | None = None
    household_result: HouseholdReportOutcome | None = None
    if isinstance(item, HouseholdReportItem):
        if item.result is not None:
            reform = item.result.reform
            household_result = household_report_outcome(
                item.result.baseline.household,
                None if reform is None else reform.household,
            )
    elif item.result is not None:
        result = item.result.model_dump(mode="json")
        if isinstance(item, ReportItem):
            constituencies, local_authorities, districts = (
                _area_count(result, field) for field in AREA_LIST_FIELDS
            )
            area_counts = AreaCounts(
                constituencies=constituencies,
                local_authorities=local_authorities,
                congressional_districts=districts,
            )
    return SavedReportDetail(
        saved_report=summary,
        kind=item.kind,
        run=run,
        result=result,
        area_counts=area_counts,
        household_result=household_result,
    )


def _household_detail(
    summary: SavedHouseholdSummary,
    default_year: int | None,
    document: Mapping[str, Any],
) -> SavedHouseholdDetail:
    spm = document.get("spm")
    return SavedHouseholdDetail(
        saved_household=summary,
        default_year=default_year,
        people=list(document.get("people", [])),
        groups={
            collection: list(records)
            for collection, records in document.items()
            if collection not in {"people", "spm"} and isinstance(records, list)
        },
        spm=spm if isinstance(spm, dict) else None,
    )


class ReadTools:
    """The read tools, bound to the services the routes would use."""

    def __init__(
        self, dependencies: NativeRouteDependencies, settings: McpSettings
    ) -> None:
        """Read through ``dependencies``' services, linking into ``settings``' app."""
        self._dependencies = dependencies
        self._settings = settings

    def _admin(self) -> UserPrincipal:
        return mcp_admin_principal(self._dependencies)

    def list_saved_reports(
        self, country: CountryArgument, offset: OffsetArgument = 0
    ) -> SavedReportPage:
        """List your saved reports, as the app lists them."""
        principal = self._admin()
        factory = (
            self._dependencies.v2_user_report_service_factory
            or _default_v2_user_report_service_factory
        )
        page = _tool_result(
            user_resource_operation(
                lambda: factory().list_user_reports(
                    principal=principal,
                    country_id=country,
                    offset=offset,
                    limit=TOOL_PAGE_SIZE,
                )
            )
        )
        return SavedReportPage(
            items=[_report_summary(self._settings, item) for item in page.items],
            next_offset=_next_offset(offset, len(page.items), has_more=page.has_more),
        )

    def read_saved_report(
        self, country: CountryArgument, saved_report_id: UUID
    ) -> SavedReportDetail:
        """Read one of your saved reports with the result its page shows."""
        principal = self._admin()
        not_found = f"No saved report {saved_report_id} was found"
        user_reports = (
            self._dependencies.v2_user_report_service_factory
            or _default_v2_user_report_service_factory
        )
        association = _tool_result(
            user_resource_operation(
                lambda: user_reports().get_user_report(
                    principal=principal,
                    country_id=country,
                    association_id=saved_report_id,
                )
            ),
            not_found=not_found,
        )
        summary = _report_summary(self._settings, association)
        report_id = association.report_id
        if report_id is None:
            return SavedReportDetail(
                saved_report=summary,
                kind=None,
                run=None,
                result=None,
                area_counts=None,
                household_result=None,
            )
        stored_reports = (
            self._dependencies.v2_stored_report_service_factory
            or _default_v2_stored_report_service_factory
        )

        def read_report() -> StoredReportRead:
            # The run the saved report's page shows.
            return stored_reports().get_report(
                country_id=country,
                report_id=report_id,
                run_id=association.current_run_id,
                requester=principal,
            )

        read = simulation_resource_operation(
            read_report,
            REPORT_ERROR_MAPPINGS,
            refusals=REPORT_REFUSALS,
            event="v2_mcp_report_read_failed",
            fallback_message="V2 report operation failed",
        )
        # Narrowed here: a generic over the read's union of kinds would join
        # them into their base class.
        if isinstance(read, JSONResponse):
            raise _tool_error(
                read, not_found=f"The report saved as {saved_report_id} was not found"
            )
        return report_detail(summary, report_item(read))

    def list_saved_reforms(
        self, country: CountryArgument, offset: OffsetArgument = 0
    ) -> SavedReformPage:
        """List your saved reforms, as the app lists them."""
        principal = self._admin()
        factory = (
            self._dependencies.v2_user_policy_service_factory
            or _default_v2_user_policy_service_factory
        )
        page = _tool_result(
            user_resource_operation(
                lambda: factory().list_user_policies(
                    principal=principal,
                    country_id=country,
                    offset=offset,
                    limit=TOOL_PAGE_SIZE,
                )
            )
        )
        return SavedReformPage(
            items=[_reform_summary(item) for item in page.items],
            next_offset=_next_offset(offset, len(page.items), has_more=page.has_more),
        )

    def read_saved_reform(
        self, country: CountryArgument, saved_reform_id: UUID
    ) -> SavedReformDetail:
        """Read one of your saved reforms: the parameter values it sets, by period."""
        principal = self._admin()
        user_policies = (
            self._dependencies.v2_user_policy_service_factory
            or _default_v2_user_policy_service_factory
        )
        association = _tool_result(
            user_resource_operation(
                lambda: user_policies().get_user_policy(
                    principal=principal,
                    country_id=country,
                    association_id=saved_reform_id,
                )
            ),
            not_found=f"No saved reform {saved_reform_id} was found",
        )
        summary = _reform_summary(association)
        policy_id = association.policy_id
        if policy_id is None:
            return SavedReformDetail(saved_reform=summary, parameter_values=[])
        policies = (
            self._dependencies.v2_policy_service_factory
            or _default_v2_policy_service_factory
        )
        policy = _tool_result(
            run_v2_operation(
                lambda: policies().get_policy(country_id=country, policy_id=policy_id),
                POLICY_ERROR_MAPPINGS,
                fallback_message="V2 policy operation failed",
            ),
            not_found=f"The reform saved as {saved_reform_id} was not found",
        )
        return SavedReformDetail(
            saved_reform=summary,
            parameter_values=[
                ReformParameterValue(
                    parameter_name=value.parameter_name,
                    value=value.value,
                    start_date=value.start_date,
                    end_date=value.end_date,
                )
                for value in policy.parameter_values
            ],
        )

    def list_saved_households(
        self, country: CountryArgument, offset: OffsetArgument = 0
    ) -> SavedHouseholdPage:
        """List your saved households, as the app lists them."""
        principal = self._admin()
        factory = (
            self._dependencies.v2_user_household_service_factory
            or _default_v2_user_household_service_factory
        )
        page = _tool_result(
            user_resource_operation(
                lambda: factory().list_user_households(
                    principal=principal,
                    country_id=country,
                    offset=offset,
                    limit=TOOL_PAGE_SIZE,
                )
            )
        )
        return SavedHouseholdPage(
            items=[_household_summary(self._settings, item) for item in page.items],
            next_offset=_next_offset(offset, len(page.items), has_more=page.has_more),
        )

    def read_saved_household(
        self, country: CountryArgument, saved_household_id: UUID
    ) -> SavedHouseholdDetail:
        """Read one of your saved households: its people, groups and input values."""
        principal = self._admin()
        user_households = (
            self._dependencies.v2_user_household_service_factory
            or _default_v2_user_household_service_factory
        )
        association = _tool_result(
            user_resource_operation(
                lambda: user_households().get_user_household(
                    principal=principal,
                    country_id=country,
                    association_id=saved_household_id,
                )
            ),
            not_found=f"No saved household {saved_household_id} was found",
        )
        summary = _household_summary(self._settings, association)
        household_id = association.household_id
        if household_id is None:
            return SavedHouseholdDetail(
                saved_household=summary,
                default_year=None,
                people=[],
                groups={},
                spm=None,
            )
        households = (
            self._dependencies.v2_household_service_factory
            or _default_v2_household_service_factory
        )
        household = _tool_result(
            run_v2_operation(
                lambda: households().get_household(
                    country_id=country, household_id=household_id
                ),
                HOUSEHOLD_ERROR_MAPPINGS,
                fallback_message="V2 household operation failed",
            ),
            not_found=f"The household saved as {saved_household_id} was not found",
        )
        return _household_detail(
            summary, household.default_year, household.household_data
        )

    def search_parameters(
        self,
        country: CountryArgument,
        text: SearchTextArgument,
        offset: OffsetArgument = 0,
    ) -> ParameterSearchPage:
        """Find policy parameters by name, label or description."""
        self._admin()
        page = _tool_result(
            run_metadata_read(
                self._dependencies,
                lambda reader: reader.list_parameters(
                    country,
                    None,
                    offset=offset,
                    limit=TOOL_PAGE_SIZE,
                    parameter_filter=ParameterFilter(search=text),
                ),
            )
        )
        return ParameterSearchPage(
            policyengine_version=page.policyengine_version,
            items=page.items,
            next_offset=_next_offset(offset, len(page.items), has_more=page.has_more),
        )

    def search_variables(
        self,
        country: CountryArgument,
        text: SearchTextArgument,
        offset: OffsetArgument = 0,
    ) -> VariableSearchPage:
        """Find variables by name, label or description."""
        self._admin()
        page = _tool_result(
            run_metadata_read(
                self._dependencies,
                lambda reader: reader.list_variables(
                    country,
                    None,
                    offset=offset,
                    limit=TOOL_PAGE_SIZE,
                    search=text,
                ),
            )
        )
        return VariableSearchPage(
            policyengine_version=page.policyengine_version,
            items=page.items,
            next_offset=_next_offset(offset, len(page.items), has_more=page.has_more),
        )


TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_saved_reports": (
        "List your saved PolicyEngine reports for a country, 100 at a time, in "
        "the order the app lists them. Each has its link in the app; pass "
        "next_offset as offset for the next page."
    ),
    "read_saved_report": (
        "Read one of your saved reports, by the id list_saved_reports gives: "
        "the run its page shows, the .py version it ran on and its result. An "
        "economy result leaves out its area lists and counts them; a household "
        "report gives net income and each value the reform changes."
    ),
    "list_saved_reforms": (
        "List your saved PolicyEngine reforms for a country, 100 at a time; "
        "pass next_offset as offset for the next page."
    ),
    "read_saved_reform": (
        "Read one of your saved reforms, by the id list_saved_reforms gives: "
        "the value it sets for each parameter, by period."
    ),
    "list_saved_households": (
        "List your saved PolicyEngine households for a country, 100 at a time. "
        "Each has its link in the app; pass next_offset as offset for the next "
        "page."
    ),
    "read_saved_household": (
        "Read one of your saved households, by the id list_saved_households "
        "gives: its people, its groups and their input values."
    ),
    "search_parameters": (
        "Find a country's policy parameters whose name, label or description "
        "contains the text, 100 at a time, from the .py version PolicyEngine runs."
    ),
    "search_variables": (
        "Find a country's variables whose name, label or description contains "
        "the text, 100 at a time, from the .py version PolicyEngine runs."
    ),
}


def register_read_tools(
    server: MCPServer, dependencies: NativeRouteDependencies, settings: McpSettings
) -> None:
    """Add the eight read tools to ``server``."""
    tools = ReadTools(dependencies, settings)
    handlers: dict[str, Callable[..., Any]] = {
        "list_saved_reports": tools.list_saved_reports,
        "read_saved_report": tools.read_saved_report,
        "list_saved_reforms": tools.list_saved_reforms,
        "read_saved_reform": tools.read_saved_reform,
        "list_saved_households": tools.list_saved_households,
        "read_saved_household": tools.read_saved_household,
        "search_parameters": tools.search_parameters,
        "search_variables": tools.search_variables,
    }
    for name, handler in handlers.items():
        server.add_tool(
            handler,
            name=name,
            description=TOOL_DESCRIPTIONS[name],
            annotations=READ_ONLY,
            structured_output=True,
        )

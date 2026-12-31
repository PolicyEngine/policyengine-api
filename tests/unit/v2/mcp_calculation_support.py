"""Stand-ins and helpers for the tests of the MCP server's calculation tools.

The tools are called on an MCP server they are registered on, as the
signed-in person the request's verified token names. Every service they
call is a stand-in, :class:`Services`, that records its calls, so each
test can say what was submitted, stored and started, and that a person
who isn't an admin starts nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import anyio
import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from policyengine_api.fastapi_routes.v2.mcp.calculation_tool_support import (
    CalculationWait,
    register_calculation_tools,
)
from policyengine_api.fastapi_routes.v2.mcp.token_support import McpSettings

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.models import UserType
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationOutput,
    HouseholdCalculationRead,
    HouseholdCalculationSubmitted,
    HouseholdJobStatusName,
)
from policyengine_api.services.v2.metadata.types import (
    MetadataCanonicalParameterValue,
    MetadataDetailResult,
    MetadataModel,
    MetadataModelSelectionResult,
    MetadataModelVersionDetail,
    MetadataPageResult,
    MetadataParameterSummary,
    MetadataRegion,
    MetadataRegionType,
)
from policyengine_api.services.v2.metadata.validators import (
    MetadataResourceNotFoundError,
)
from policyengine_api.services.v2.policies.types import (
    NativePolicyCreation,
    NativePolicyCreationInput,
)
from policyengine_api.services.v2.stored_reports.types import (
    HouseholdReportRead,
    ReportSimulationRead,
)
from policyengine_api.services.v2.user_households.types import UserHouseholdRead
from policyengine_api.services.v2.user_households.validators import (
    UserHouseholdNotFoundError,
)
from policyengine_api.services.v2.user_policies.types import (
    UserPolicyCreateFields,
    UserPolicyRead,
)
from policyengine_api.services.v2.user_policies.validators import (
    UserPolicyNotFoundError,
)
from policyengine_api.services.v2.user_reports.types import (
    UserReportCreateFields,
    UserReportRead,
)
from policyengine_api.services.v2.user_types.validators import require_minimum_user_type
from tests.unit.v2.household_calculation_support import policy_read
from tests.unit.v2.stored_report_support import (
    CREATED_AT,
    CURRENT_VERSIONS,
    report_read,
    report_run_read,
)

if TYPE_CHECKING:
    from policyengine_api.services.v2.identity.types import AccountPrincipal

ISSUER = "https://users.example.test/"


ADMIN_SUBJECT = "auth0|admin"


STANDARD_SUBJECT = "auth0|standard"


AUTHOR_SUBJECT = "auth0|author"


UNSTORED_SUBJECT = "auth0|never-opened-app-v3"


APP_URL = "https://app.example.test"


SETTINGS = McpSettings(
    resource_url="https://api.example.test/v2/mcp", issuer=ISSUER, app_url=APP_URL
)


USER_ID = UUID("00000000-0000-4000-8000-00000000f001")


CALCULATION_ID = UUID("00000000-0000-4000-8000-00000000f002")


CATALOG_VERSION_ID = UUID("00000000-0000-4000-8000-00000000f003")


MODEL_ID = UUID("00000000-0000-4000-8000-00000000f004")


PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f005")


NEW_POLICY_ID = UUID("00000000-0000-4000-8000-00000000f006")


SAVED_POLICY_ID = UUID("00000000-0000-4000-8000-00000000f007")


NEW_USER_POLICY_ID = UUID("00000000-0000-4000-8000-00000000f008")


SAVED_USER_POLICY_ID = UUID("00000000-0000-4000-8000-00000000f009")


USER_HOUSEHOLD_ID = UUID("00000000-0000-4000-8000-00000000f00a")


HOUSEHOLD_ID = UUID("00000000-0000-4000-8000-00000000f00b")


USER_REPORT_ID = UUID("00000000-0000-4000-8000-00000000f00c")


NEW_RUN_ID = UUID("00000000-0000-4000-8000-00000000f00d")


REGION_ID = UUID("00000000-0000-4000-8000-00000000f00e")


DATASET_ID = UUID("00000000-0000-4000-8000-00000000f00f")


CTC_PARAMETER = "gov.irs.credits.ctc.amount.base[0].amount"


# Stand-ins for parameters whose values are true or false, and text.
BOOLEAN_PARAMETER = "gov.contrib.ctc.fully_refundable.in_effect"


TEXT_PARAMETER = "gov.contrib.example.filing_rule"


BOOLEAN_PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f012")


TEXT_PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f013")


# Numeric parameters whose catalog data_type names no Python number type:
# numpy's float64, and NoneType for one whose 2025 value is null.
FLOAT64_PARAMETER = "gov.irs.gross_income.retirement_contributions.limit.ira"


NONE_TYPE_PARAMETER = "gov.dwp.state_pension.triple_lock.outturn"


NULL_ONLY_PARAMETER = "gov.contrib.example.unset_threshold"


FLOAT64_PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f014")


NONE_TYPE_PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f015")


NULL_ONLY_PARAMETER_ID = UUID("00000000-0000-4000-8000-00000000f016")


WHOLE_PERIOD = "2026-01-01.2100-12-31"


CTC_REFORM = {CTC_PARAMETER: {"2026-01-01.2100-12-31": 3000}}


# A single adult in Utah earning 50,000 in 2026: the household the staging
# check calculates.
UTAH_ADULT: dict[str, Any] = {
    "people": {"you": {"age": 40, "employment_income": 50_000}},
    "tax_units": {"your tax unit": {"members": ["you"]}},
    "families": {"your family": {"members": ["you"]}},
    "spm_units": {"your spm unit": {"members": ["you"]}},
    "marital_units": {"your marital unit": {"members": ["you"]}},
    "households": {"your household": {"members": ["you"], "state_name": "UT"}},
}


UTAH_NET_INCOME = 42_119.5


UTAH_ADULT_CALCULATED: dict[str, Any] = {
    "people": {"you": {"age": {"2026": 40}, "employment_income": {"2026": 50_000}}},
    "households": {
        "your household": {
            "members": ["you"],
            "state_name": {"2026": "UT"},
            "household_net_income": {"2026": UTAH_NET_INCOME},
        }
    },
}


ALL_TOOLS = (
    "calculate_household",
    "read_household_calculation",
    "list_regions",
    "create_report",
)


def principal_token(subject: str) -> AuthenticatedUser:
    """Return the person the SDK's token check would set for ``subject``."""
    return AuthenticatedUser(
        AccessToken(
            token="verified-token",
            client_id="assistant-client",
            scopes=[],
            subject=subject,
            claims={"iss": ISSUER},
        )
    )


def calculation_read(
    status: HouseholdJobStatusName = "succeeded",
    *,
    version: str = POLICYENGINE_VERSION,
) -> HouseholdCalculationRead:
    """Return the Utah adult's calculation as household_jobs records it."""
    succeeded = status == "succeeded"
    return HouseholdCalculationRead(
        calculation_id=CALCULATION_ID,
        country_id="us",
        household_id=None,
        policy_id=None,
        dynamic_id=None,
        year=2026,
        catalog_version_id=CATALOG_VERSION_ID,
        country_package_version="1.700.0",
        policyengine_version=version,
        status=status,
        created_at=CREATED_AT,
        started_at=CREATED_AT,
        completed_at=CREATED_AT if succeeded else None,
        result=(
            HouseholdCalculationOutput(
                household=UTAH_ADULT_CALCULATED,
                warnings=(),
                spm_config=None,
                spm_provenance=None,
            )
            if succeeded
            else None
        ),
        error=None,
    )


def economy_report_read(*, version: str = POLICYENGINE_VERSION) -> Any:
    """Return a new society-wide report with its pending run on ``version``."""
    return report_read(
        status="pending",
        run=report_run_read(
            id=NEW_RUN_ID,
            status="pending",
            policyengine_version=version,
            completed_at=None,
        ),
        result=None,
        cliffs=None,
    )


def catalog_parameter(
    parameter_id: UUID, name: str, data_type: str
) -> MetadataParameterSummary:
    """Return a policy parameter of the running catalog with ``data_type`` values."""
    return MetadataParameterSummary(
        id=parameter_id,
        name=name,
        label=None,
        description=None,
        data_type=data_type,
        unit=None,
        period="year",
        economy=True,
        household=True,
    )


CATALOG_PARAMETERS = (
    catalog_parameter(PARAMETER_ID, CTC_PARAMETER, "float"),
    catalog_parameter(BOOLEAN_PARAMETER_ID, BOOLEAN_PARAMETER, "bool"),
    catalog_parameter(TEXT_PARAMETER_ID, TEXT_PARAMETER, "str"),
    catalog_parameter(FLOAT64_PARAMETER_ID, FLOAT64_PARAMETER, "float64"),
    catalog_parameter(NONE_TYPE_PARAMETER_ID, NONE_TYPE_PARAMETER, "NoneType"),
    catalog_parameter(NULL_ONLY_PARAMETER_ID, NULL_ONLY_PARAMETER, "NoneType"),
)


# Each stand-in parameter's current-law values, which app v3 types a value by.
CURRENT_LAW_VALUES: dict[UUID, tuple[Any, ...]] = {
    PARAMETER_ID: (2000, 2200),
    BOOLEAN_PARAMETER_ID: (False, True),
    TEXT_PARAMETER_ID: ("single", "joint"),
    FLOAT64_PARAMETER_ID: (6500.0, 7000.0),
    NONE_TYPE_PARAMETER_ID: (None, 0.031),
    NULL_ONLY_PARAMETER_ID: (None,),
}


# The years the stand-in catalog has society-wide data for.
CATALOG_YEARS = list(range(2024, 2037))


CREATED_REPORT_ID = UUID("00000000-0000-4000-8000-00000000f017")


CATALOG_REGION_CODES = frozenset({"us", "state/ut"})


def household_report_read() -> HouseholdReportRead:
    """Return a new household report of current law alone, with its pending run."""
    return HouseholdReportRead(
        id=UUID("00000000-0000-4000-8000-00000000f010"),
        country_id="us",
        label=None,
        description=None,
        dataset_independent_key=None,
        year=2026,
        baseline_simulation=ReportSimulationRead(
            id=UUID("00000000-0000-4000-8000-00000000f011"),
            policy_id=None,
            dynamic_id=None,
        ),
        reform_simulation=None,
        options={},
        created_at=CREATED_AT,
        current_versions=CURRENT_VERSIONS,
        kind="household",
        household_id=HOUSEHOLD_ID,
        status="pending",
        run=report_run_read(
            id=NEW_RUN_ID,
            status="pending",
            policyengine_version=POLICYENGINE_VERSION,
            reform_simulation_run_id=None,
            completed_at=None,
        ),
        result=None,
        failure=None,
        calculated_variables=None,
    )


@dataclass
class Services:
    """Stand-ins for every service the calculation tools call.

    Each call is recorded in ``calls`` as its service and method's name with
    its arguments. ``user_types`` holds each stored person's type; a person
    not in it has no stored user, and counts as ``standard``.
    """

    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    user_types: dict[str, UserType] = field(
        default_factory=lambda: {
            ADMIN_SUBJECT: UserType.ADMIN,
            STANDARD_SUBJECT: UserType.STANDARD,
            AUTHOR_SUBJECT: UserType.AUTHOR,
        }
    )
    calculation_reads: list[HouseholdCalculationRead] = field(
        default_factory=lambda: [calculation_read()]
    )
    economy_report: Any = field(default_factory=economy_report_read)
    household_report: HouseholdReportRead = field(default_factory=household_report_read)
    # Each failure, when set, is raised by the call it is named after.
    calculation_read_failure: Exception | None = None
    report_failure: Exception | None = None
    user_report_failure: Exception | None = None
    # A saved reform or household from the older system has no API v2 record.
    older_saved_reform: bool = False
    older_saved_household: bool = False
    # The most items each catalog list answers a page; None answers them all.
    catalog_page_size: int | None = None

    def record(self, name: str, **arguments: Any) -> None:
        self.calls.append((name, arguments))

    def called(self, name: str) -> list[dict[str, Any]]:
        """Return the arguments of each call to ``name``."""
        return [arguments for called, arguments in self.calls if called == name]

    # V2UserTypeService
    def require_minimum_user_type(
        self, *, principal: AccountPrincipal, minimum: UserType
    ) -> UserType:
        subject = getattr(principal, "subject", "")
        return require_minimum_user_type(
            self.user_types.get(subject, UserType.STANDARD), minimum
        )

    # V2HouseholdCalculationService
    def submit_calculation(self, calculation: Any) -> HouseholdCalculationSubmitted:
        self.record("submit_calculation", calculation=calculation)
        return HouseholdCalculationSubmitted(
            calculation_id=CALCULATION_ID,
            status="pending",
            country_id="us",
            household_id=None,
            policy_id=None,
            dynamic_id=None,
            year=2026,
        )

    def get_calculation(self, calculation_id: UUID) -> HouseholdCalculationRead:
        self.record("get_calculation", calculation_id=calculation_id)
        if self.calculation_read_failure is not None:
            raise self.calculation_read_failure
        if len(self.calculation_reads) > 1:
            return self.calculation_reads.pop(0)
        return self.calculation_reads[0]

    # V2MetadataService
    def close(self) -> None:
        pass

    def list_regions(
        self, country_id: str, policyengine_version: Any = None, **page: Any
    ) -> Any:
        self.record(
            "list_regions",
            country_id=country_id,
            policyengine_version=policyengine_version,
            **page,
        )
        region = MetadataRegion(
            id=REGION_ID,
            code="state/ut",
            label="Utah",
            region_type=MetadataRegionType.STATE,
            requires_filter=True,
            filter_field="state_code",
            filter_value="UT",
            filter_strategy="row_filter",
            parent_code="us",
            state_code="UT",
            state_name="Utah",
            default_dataset_id=DATASET_ID,
        )
        return MetadataPageResult[MetadataRegion](
            policyengine_version=POLICYENGINE_VERSION,
            items=[region],
            offset=page.get("offset", 0),
            limit=page.get("limit", 100),
            has_more=True,
        )

    def get_region_by_code(
        self, country_id: str, region_code: str, policyengine_version: Any = None
    ) -> Any:
        self.record(
            "get_region_by_code",
            country_id=country_id,
            region_code=region_code,
            policyengine_version=policyengine_version,
        )
        if region_code not in CATALOG_REGION_CODES:
            msg = f"region {region_code!r} was not found"
            raise MetadataResourceNotFoundError(msg)
        page = self.list_regions(country_id, policyengine_version)
        return MetadataDetailResult[MetadataRegion](
            policyengine_version=page.policyengine_version,
            item=page.items[0].model_copy(update={"code": region_code}),
        )

    def list_parameters(
        self, country_id: str, policyengine_version: Any = None, **page: Any
    ) -> Any:
        self.record(
            "list_parameters",
            country_id=country_id,
            policyengine_version=policyengine_version,
            **page,
        )
        names = page["parameter_filter"].names or ()
        return self.catalog_page(
            MetadataPageResult[MetadataParameterSummary],
            [item for item in CATALOG_PARAMETERS if item.name in names],
            **page,
        )

    def list_parameter_values(
        self, country_id: str, policyengine_version: Any = None, **page: Any
    ) -> Any:
        self.record(
            "list_parameter_values",
            country_id=country_id,
            policyengine_version=policyengine_version,
            **page,
        )
        names = page["value_filter"].parameter_names or ()
        values = [
            MetadataCanonicalParameterValue(
                id=UUID(int=index + 1),
                parameter_id=parameter.id,
                value=value,
                start_date=datetime(2020 + index, 1, 1, tzinfo=UTC),
                end_date=None,
            )
            for parameter in CATALOG_PARAMETERS
            if parameter.name in names
            for index, value in enumerate(CURRENT_LAW_VALUES[parameter.id])
        ]
        return self.catalog_page(
            MetadataPageResult[MetadataCanonicalParameterValue], values, **page
        )

    def catalog_page(self, page_type: Any, items: list[Any], **page: Any) -> Any:
        """Return the page of ``items`` that ``page``'s offset starts."""
        offset = page.get("offset", 0)
        limit = page.get("limit", 100)
        if self.catalog_page_size is not None:
            limit = min(limit, self.catalog_page_size)
        return page_type(
            policyengine_version=POLICYENGINE_VERSION,
            items=items[offset : offset + limit],
            offset=offset,
            limit=limit,
            has_more=offset + limit < len(items),
        )

    def get_model_by_country(
        self, country_id: str, policyengine_version: Any = None
    ) -> MetadataModelSelectionResult:
        self.record(
            "get_model_by_country",
            country_id=country_id,
            policyengine_version=policyengine_version,
        )
        return MetadataModelSelectionResult(
            policyengine_version=POLICYENGINE_VERSION,
            model=MetadataModel(id=MODEL_ID, name="policyengine-us", description=None),
            model_version=MetadataModelVersionDetail(
                id=CATALOG_VERSION_ID,
                model_id=MODEL_ID,
                version="1.700.0",
                description=None,
                current_law_id=1,
                metadata_time_periods=CATALOG_YEARS,
            ),
        )

    # V2PolicyService
    def create_policy(self, command: NativePolicyCreationInput) -> NativePolicyCreation:
        self.record("create_policy", command=command)
        return NativePolicyCreation(
            item=replace(policy_read(), id=NEW_POLICY_ID), created=True
        )

    # V2UserPolicyService
    def get_user_policy(
        self, *, principal: AccountPrincipal, country_id: str, association_id: UUID
    ) -> UserPolicyRead:
        self.record(
            "get_user_policy",
            principal=principal,
            country_id=country_id,
            association_id=association_id,
        )
        if association_id != SAVED_USER_POLICY_ID:
            msg = f"user-policy association {association_id} was not found"
            raise UserPolicyNotFoundError(msg)
        if self.older_saved_reform:
            return user_policy_read(SAVED_USER_POLICY_ID, None)
        return user_policy_read(SAVED_USER_POLICY_ID, SAVED_POLICY_ID)

    def create_user_policy(
        self, *, principal: AccountPrincipal, association_input: UserPolicyCreateFields
    ) -> UserPolicyRead:
        self.record(
            "create_user_policy",
            principal=principal,
            association_input=association_input,
        )
        return user_policy_read(NEW_USER_POLICY_ID, NEW_POLICY_ID)

    # V2UserHouseholdService
    def get_user_household(
        self, *, principal: AccountPrincipal, country_id: str, association_id: UUID
    ) -> UserHouseholdRead:
        self.record(
            "get_user_household",
            principal=principal,
            country_id=country_id,
            association_id=association_id,
        )
        if association_id != USER_HOUSEHOLD_ID:
            msg = f"user-household association {association_id} was not found"
            raise UserHouseholdNotFoundError(msg)
        return UserHouseholdRead(
            id=USER_HOUSEHOLD_ID,
            country_id="us",
            user_id=USER_ID,
            household_id=None if self.older_saved_household else HOUSEHOLD_ID,
            legacy_household_id=17 if self.older_saved_household else None,
            name="Utah adult",
            description=None,
            archived=False,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )

    # V2StoredReportService
    def create_report(
        self, report_input: Any, *, requester: AccountPrincipal | None = None
    ) -> Any:
        self.record("create_report", report_input=report_input, requester=requester)
        if self.report_failure is not None:
            raise self.report_failure
        if report_input.kind == "household":
            return self.household_report
        return self.economy_report

    # V2UserReportService
    def create_user_report(
        self, *, principal: Any, association_input: UserReportCreateFields
    ) -> UserReportRead:
        self.record(
            "create_user_report",
            principal=principal,
            association_input=association_input,
        )
        if self.user_report_failure is not None:
            raise self.user_report_failure
        fields = association_input
        return UserReportRead(
            id=USER_REPORT_ID,
            country_id=fields.country_id,
            user_id=USER_ID,
            report_id=fields.report_id,
            legacy_report_id=None,
            name=fields.name,
            description=None,
            user_policy_id=fields.user_policy_id,
            baseline_user_policy_id=None,
            source_note=None,
            provisions=None,
            validation=None,
            budget_window_years=None,
            last_run_at=fields.last_run_at,
            current_run_id=fields.current_run_id,
            owner_chooses_run=False,
            copied_from_user_report_id=None,
            archived=False,
            show_households=False,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )

    def service_factories(self) -> dict[str, Any]:
        """Return a factory of these stand-ins for each service the tools call."""

        def this() -> Any:
            return self

        return {
            "v2_metadata_reader_factory": this,
            "v2_policy_service_factory": this,
            "v2_household_calculation_service_factory": this,
            "v2_stored_report_service_factory": this,
            "v2_user_policy_service_factory": this,
            "v2_user_household_service_factory": this,
            "v2_user_report_service_factory": this,
            "v2_user_type_service_factory": this,
        }

    def dependencies(self) -> NativeRouteDependencies:
        """Return route dependencies whose every factory answers these stand-ins."""
        return NativeRouteDependencies(
            readiness_probe=lambda: True,
            gateway_client_factory=lambda: None,
            metadata_reader_factory=lambda: None,
            **self.service_factories(),
        )

    def stored_or_started(self) -> list[str]:
        """Return the calls that submit, store or start anything."""
        writes = {
            "submit_calculation",
            "create_policy",
            "create_user_policy",
            "create_report",
            "create_user_report",
        }
        return [name for name, _ in self.calls if name in writes]


def user_policy_read(association_id: UUID, policy_id: UUID | None) -> UserPolicyRead:
    """Return a saved reform; one without ``policy_id`` is from the older system."""
    return UserPolicyRead(
        id=association_id,
        country_id="us",
        user_id=USER_ID,
        policy_id=policy_id,
        legacy_policy_id=17 if policy_id is None else None,
        name="$3,000 child tax credit",
        description=None,
        baseline="current-law",
        provenance={"source": "chat", "ref": None, "confidence": None},
        archived=False,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


@dataclass
class FakeClock:
    """A clock that moves only when the tool sleeps."""

    now: float = 0.0
    sleeps: list[float] = field(default_factory=list)

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def tool_server(
    services: Services, *, wait: CalculationWait | None = None
) -> MCPServer:
    """Return an MCP server with the calculation tools on ``services``."""
    server = MCPServer("PolicyEngine test")
    if wait is None:
        register_calculation_tools(server, services.dependencies(), SETTINGS)
    else:
        register_calculation_tools(server, services.dependencies(), SETTINGS, wait=wait)
    return server


def call(
    server: MCPServer,
    name: str,
    arguments: dict[str, Any],
    *,
    subject: str = ADMIN_SUBJECT,
) -> dict[str, Any]:
    """Call the tool as ``subject`` and return its structured answer."""

    async def run() -> dict[str, Any]:
        token = auth_context_var.set(principal_token(subject))
        try:
            result = await server.call_tool(name, arguments)
        finally:
            auth_context_var.reset(token)
        assert not getattr(result, "is_error", False), result
        structured = getattr(result, "structured_content", None)
        assert isinstance(structured, dict), result
        return structured

    return anyio.run(run)


def refusal(
    server: MCPServer,
    name: str,
    arguments: dict[str, Any],
    *,
    subject: str = ADMIN_SUBJECT,
) -> str:
    """Call the tool as ``subject`` and return the tool error it answers."""

    async def run() -> str:
        token = auth_context_var.set(principal_token(subject))
        try:
            with pytest.raises(ToolError) as raised:
                await server.call_tool(name, arguments)
        finally:
            auth_context_var.reset(token)
        return str(raised.value)

    return anyio.run(run)


def calculation_arguments(**changes: Any) -> dict[str, Any]:
    return {
        "country": "us",
        "year": 2026,
        "household": UTAH_ADULT,
        "variables": ["household_net_income"],
        **changes,
    }


def economy_report_arguments(**changes: Any) -> dict[str, Any]:
    return {
        "country": "us",
        "kind": "economy",
        "name": "$3,000 child tax credit",
        "year": 2026,
        "reform": CTC_REFORM,
        "region_code": "state/ut",
        **changes,
    }

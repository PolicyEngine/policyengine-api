"""Tests for the MCP server's calculation tools.

``calculate_household``, ``read_household_calculation``, ``list_regions`` and
``create_report`` are called on an MCP server they are registered on, as the
signed-in person the request's verified token names. Every service they call
is a stand-in that records its calls, so each test can say what was
submitted, stored and started, and that a person who isn't an admin starts
nothing.
"""

from __future__ import annotations

import json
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
from policyengine_api.fastapi_routes.v2.mcp.token_support import (
    MCP_ADMINS_ONLY_MESSAGE,
    McpSettings,
)
from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.models import UserType
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.services.v2.household_calculations.types import (
    HouseholdCalculationOutput,
    HouseholdCalculationRead,
    HouseholdCalculationSubmitted,
    HouseholdJobStatusName,
    InlineHouseholdCalculationInput,
)
from policyengine_api.services.v2.metadata.types import (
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
from policyengine_api.services.v2.simulation_service.types import (
    EconomyReportCreationInput,
    HouseholdReportCreationInput,
    PolicyChoice,
    SimulationServiceUnavailableError,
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
from policyengine_api.services.v2.user_types.validators import (
    require_minimum_user_type,
)
from tests.unit.credential_token_support import USER_SUBJECT
from tests.unit.v2.household_calculation_support import policy_read
from tests.unit.v2.mcp_support import (
    ADMINS_ONLY_MESSAGE,
    call_tool,
    configure_mcp,
    mcp_application,
    mcp_client,
    mcp_token,
    tool_error_text,
)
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
)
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
        return MetadataPageResult[MetadataParameterSummary](
            policyengine_version=POLICYENGINE_VERSION,
            items=[item for item in CATALOG_PARAMETERS if item.name in names],
            offset=page.get("offset", 0),
            limit=page.get("limit", 100),
            has_more=False,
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
                metadata_time_periods=[2026],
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


def test_calculate_household_submits_the_inline_form() -> None:
    services = Services()

    answer = call(tool_server(services), "calculate_household", calculation_arguments())

    (submission,) = services.called("submit_calculation")
    calculation = submission["calculation"]
    assert isinstance(calculation, InlineHouseholdCalculationInput)
    assert calculation.country_id == "us"
    assert calculation.year == 2026
    assert calculation.household == UTAH_ADULT
    assert calculation.policy is None
    assert calculation.variables == ["household_net_income"]
    assert answer["calculation_id"] == str(CALCULATION_ID)
    assert answer["status"] == "succeeded"
    assert answer["values"] == {
        "households": {
            "your household": {"household_net_income": {"2026": UTAH_NET_INCOME}}
        }
    }


def test_calculate_household_sends_the_reform_with_the_household() -> None:
    services = Services()

    call(
        tool_server(services),
        "calculate_household",
        calculation_arguments(reform=CTC_REFORM),
    )

    (submission,) = services.called("submit_calculation")
    assert submission["calculation"].policy == CTC_REFORM


def test_slow_calculation_returns_its_id() -> None:
    services = Services(
        calculation_reads=[calculation_read("pending"), calculation_read("running")]
    )
    clock = FakeClock()
    server = tool_server(services, wait=CalculationWait(clock=clock, sleep=clock.sleep))

    answer = call(server, "calculate_household", calculation_arguments())

    assert answer["calculation_id"] == str(CALCULATION_ID)
    assert answer["status"] == "running"
    assert answer["values"] is None
    assert clock.now == pytest.approx(25)
    assert len(services.called("get_calculation")) == 26
    assert all(seconds <= 1 for seconds in clock.sleeps)

    services.calculation_reads = [calculation_read("succeeded")]
    later = call(
        server,
        "read_household_calculation",
        {
            "country": "us",
            "calculation_id": str(CALCULATION_ID),
            "variables": ["household_net_income"],
        },
    )

    assert later["status"] == "succeeded"
    assert later["values"] == {
        "households": {
            "your household": {"household_net_income": {"2026": UTAH_NET_INCOME}}
        }
    }
    assert len(services.called("submit_calculation")) == 1


def test_read_household_calculation_refuses_another_countrys_calculation() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "read_household_calculation",
        {"country": "uk", "calculation_id": str(CALCULATION_ID)},
    )

    assert str(CALCULATION_ID) in message
    assert "not found" in message


def test_calculation_tools_return_the_installed_policyengine_version() -> None:
    services = Services()
    server = tool_server(services)

    calculated = call(server, "calculate_household", calculation_arguments())
    read = call(
        server,
        "read_household_calculation",
        {"country": "us", "calculation_id": str(CALCULATION_ID)},
    )
    created = call(server, "create_report", economy_report_arguments())

    assert calculated["policyengine_version"] == POLICYENGINE_VERSION
    assert read["policyengine_version"] == POLICYENGINE_VERSION
    assert created["policyengine_version"] == POLICYENGINE_VERSION
    (policy,) = services.called("create_policy")
    assert policy["command"].policyengine_version is None
    for read_call in services.called("list_parameters") + services.called(
        "get_model_by_country"
    ):
        assert read_call["policyengine_version"] is None


def test_calculation_answers_give_the_versions_the_job_ran_on() -> None:
    services = Services(
        calculation_reads=[calculation_read(version="9.9.9")],
        economy_report=economy_report_read(version="9.9.8"),
    )
    server = tool_server(services)

    calculated = call(server, "calculate_household", calculation_arguments())
    read = call(
        server,
        "read_household_calculation",
        {"country": "us", "calculation_id": str(CALCULATION_ID)},
    )
    created = call(server, "create_report", economy_report_arguments())

    assert calculated["policyengine_version"] == "9.9.9"
    assert read["policyengine_version"] == "9.9.9"
    assert created["policyengine_version"] == "9.9.8"


def test_create_report_saves_one_association_with_the_run() -> None:
    services = Services()

    call(tool_server(services), "create_report", economy_report_arguments())

    (policy,) = services.called("create_policy")
    command = policy["command"]
    assert command.country_id == "us"
    assert command.tax_benefit_model_id == MODEL_ID
    (value,) = command.parameter_values
    assert value.parameter_id == PARAMETER_ID
    assert value.value == 3000
    assert value.start_date == datetime(2026, 1, 1, tzinfo=UTC)
    assert value.end_date == datetime(2100, 12, 31, tzinfo=UTC)
    (user_policy,) = services.called("create_user_policy")
    saved_reform = user_policy["association_input"]
    assert saved_reform.policy_id == NEW_POLICY_ID
    assert saved_reform.name == "$3,000 child tax credit"
    assert saved_reform.baseline == "current-law"
    assert saved_reform.provenance is not None
    (report,) = services.called("create_report")
    report_input = report["report_input"]
    assert isinstance(report_input, EconomyReportCreationInput)
    assert report_input.year == 2026
    assert report_input.region_code == "state/ut"
    assert report_input.baseline == PolicyChoice()
    assert report_input.reform == PolicyChoice(policy_id=NEW_POLICY_ID)
    assert report_input.label is None
    assert report["requester"].subject == ADMIN_SUBJECT
    (user_report,) = services.called("create_user_report")
    association = user_report["association_input"]
    assert association.report_id == services.economy_report.id
    assert association.name == "$3,000 child tax credit"
    assert association.user_policy_id == NEW_USER_POLICY_ID
    assert association.current_run_id == NEW_RUN_ID
    assert services.stored_or_started() == [
        "create_policy",
        "create_user_policy",
        "create_report",
        "create_user_report",
    ]


def test_society_wide_report_covers_the_country_by_default() -> None:
    services = Services()

    call(
        tool_server(services),
        "create_report",
        economy_report_arguments(region_code=None),
    )

    (report,) = services.called("create_report")
    assert report["report_input"].region_code == "us"


def test_create_report_with_a_saved_reform_makes_no_new_reform() -> None:
    services = Services()

    answer = call(
        tool_server(services),
        "create_report",
        economy_report_arguments(
            reform=None, saved_reform_id=str(SAVED_USER_POLICY_ID)
        ),
    )

    assert services.called("create_policy") == []
    assert services.called("create_user_policy") == []
    (report,) = services.called("create_report")
    assert report["report_input"].reform == PolicyChoice(policy_id=SAVED_POLICY_ID)
    (user_report,) = services.called("create_user_report")
    assert user_report["association_input"].user_policy_id == SAVED_USER_POLICY_ID
    assert answer["saved_reform_id"] == str(SAVED_USER_POLICY_ID)


def test_household_report_without_a_reform_runs_current_law() -> None:
    services = Services()

    answer = call(
        tool_server(services),
        "create_report",
        {
            "country": "us",
            "kind": "household",
            "name": "Utah adult under current law",
            "saved_household_id": str(USER_HOUSEHOLD_ID),
        },
    )

    (report,) = services.called("create_report")
    report_input = report["report_input"]
    assert isinstance(report_input, HouseholdReportCreationInput)
    assert report_input.household_id == HOUSEHOLD_ID
    assert report_input.reform is None
    assert report_input.baseline.policy_id is None
    assert services.called("create_user_policy") == []
    (user_report,) = services.called("create_user_report")
    association = user_report["association_input"]
    assert association.user_policy_id is None
    assert association.current_run_id == NEW_RUN_ID
    assert answer["saved_reform_id"] is None
    assert answer["run_id"] == str(NEW_RUN_ID)


def test_household_report_with_a_reform_runs_it_against_current_law() -> None:
    services = Services()

    call(
        tool_server(services),
        "create_report",
        {
            "country": "us",
            "kind": "household",
            "name": "Utah adult with a $3,000 child tax credit",
            "reform": CTC_REFORM,
            "saved_household_id": str(USER_HOUSEHOLD_ID),
        },
    )

    (report,) = services.called("create_report")
    report_input = report["report_input"]
    assert report_input.baseline.policy_id is None
    assert report_input.reform is not None
    assert report_input.reform.policy_id == NEW_POLICY_ID


def test_create_report_refuses_a_society_wide_report_without_a_reform() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform=None),
    )

    assert "society-wide report" in message
    assert services.stored_or_started() == []


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        (
            economy_report_arguments(saved_reform_id=str(SAVED_USER_POLICY_ID)),
            "not both",
        ),
        (economy_report_arguments(year=None), "year"),
        (
            economy_report_arguments(saved_household_id=str(USER_HOUSEHOLD_ID)),
            "saved_household_id",
        ),
        (
            {
                "country": "us",
                "kind": "household",
                "name": "No household",
            },
            "saved_household_id",
        ),
        (
            {
                "country": "us",
                "kind": "household",
                "name": "Household with a region",
                "saved_household_id": str(USER_HOUSEHOLD_ID),
                "region_code": "state/ut",
            },
            "region_code",
        ),
        (
            {
                "country": "us",
                "kind": "household",
                "name": "Household with a year",
                "saved_household_id": str(USER_HOUSEHOLD_ID),
                "year": 2027,
            },
            "year",
        ),
    ],
)
def test_create_report_refuses_arguments_that_dont_fit_its_kind(
    arguments: dict[str, Any], words: str
) -> None:
    services = Services()

    message = refusal(tool_server(services), "create_report", arguments)

    assert words in message
    assert services.stored_or_started() == []


def test_create_report_refuses_another_persons_saved_reform() -> None:
    services = Services()
    someone_elses = UUID("00000000-0000-4000-8000-0000000000ee")

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform=None, saved_reform_id=str(someone_elses)),
    )

    assert str(someone_elses) in message
    (read,) = services.called("get_user_policy")
    assert read["principal"].subject == ADMIN_SUBJECT
    assert services.stored_or_started() == []


def test_create_report_refuses_another_persons_saved_household() -> None:
    services = Services()
    someone_elses = UUID("00000000-0000-4000-8000-0000000000ef")

    message = refusal(
        tool_server(services),
        "create_report",
        {
            "country": "us",
            "kind": "household",
            "name": "Someone else's household",
            "reform": CTC_REFORM,
            "saved_household_id": str(someone_elses),
        },
    )

    assert str(someone_elses) in message
    assert services.stored_or_started() == []


def test_create_report_refuses_a_parameter_the_model_lacks() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(
            reform={"gov.no_such_parameter": {"2026-01-01.2100-12-31": 1}}
        ),
    )

    assert "gov.no_such_parameter" in message
    assert services.stored_or_started() == []


def test_failed_report_names_the_new_saved_reform() -> None:
    services = Services(
        report_failure=SimulationServiceUnavailableError(
            "The simulation service is unavailable"
        )
    )

    message = refusal(
        tool_server(services), "create_report", economy_report_arguments()
    )

    assert (
        "The simulation service is unavailable. The new reform stays saved" in message
    )
    assert str(NEW_USER_POLICY_ID) in message
    assert services.called("create_user_policy")
    assert services.called("create_user_report") == []


def test_create_report_returns_the_association_link() -> None:
    services = Services()

    answer = call(tool_server(services), "create_report", economy_report_arguments())

    assert answer["link"] == f"{APP_URL}/us/report/{USER_REPORT_ID}"
    assert answer["saved_report_id"] == str(USER_REPORT_ID)
    assert answer["report_id"] == str(services.economy_report.id)
    assert str(services.economy_report.id) not in answer["link"]
    assert answer["run_id"] == str(NEW_RUN_ID)
    assert answer["status"] == "pending"


def test_list_regions_reads_the_running_catalog() -> None:
    services = Services()

    answer = call(
        tool_server(services),
        "list_regions",
        {"country": "us", "region_type": "state"},
    )

    (read,) = services.called("list_regions")
    assert read["policyengine_version"] is None
    assert read["region_type"] == "state"
    assert answer["regions"] == [
        {"code": "state/ut", "label": "Utah", "region_type": "state"}
    ]
    assert answer["policyengine_version"] == POLICYENGINE_VERSION
    assert answer["next_offset"] == 1


def test_no_tool_takes_a_policyengine_version() -> None:
    server = tool_server(Services())

    tools = anyio.run(server.list_tools)

    assert sorted(tool.name for tool in tools) == sorted(ALL_TOOLS)
    for tool in tools:
        schema = json.dumps(tool.input_schema)
        assert "policyengine_version" not in schema, tool.name


def refused_tool_calls() -> list[tuple[str, dict[str, Any]]]:
    return [
        ("calculate_household", calculation_arguments()),
        (
            "read_household_calculation",
            {"country": "us", "calculation_id": str(CALCULATION_ID)},
        ),
        ("list_regions", {"country": "us"}),
        ("create_report", economy_report_arguments()),
    ]


@pytest.mark.parametrize(
    "subject", [STANDARD_SUBJECT, AUTHOR_SUBJECT, UNSTORED_SUBJECT]
)
def test_standard_user_is_refused(subject: str) -> None:
    services = Services()
    server = tool_server(services)

    messages = {
        name: refusal(server, name, arguments, subject=subject)
        for name, arguments in refused_tool_calls()
    }

    assert sorted(messages) == sorted(ALL_TOOLS)
    for name, message in messages.items():
        assert MCP_ADMINS_ONLY_MESSAGE in message, name
    assert services.calls == []


@pytest.mark.parametrize(
    ("parameter", "given", "stored"),
    [
        (CTC_PARAMETER, "3000", 3000),
        (CTC_PARAMETER, " 2.5 ", 2.5),
        (CTC_PARAMETER, 3000.0, 3000),
        (CTC_PARAMETER, "inf", "Infinity"),
        (CTC_PARAMETER, float("-inf"), "-Infinity"),
        (BOOLEAN_PARAMETER, "true", True),
        (BOOLEAN_PARAMETER, 0, False),
        (TEXT_PARAMETER, "single", "single"),
    ],
)
def test_reform_values_are_typed_as_app_v3_types_them(
    parameter: str, given: Any, stored: Any
) -> None:
    services = Services()

    call(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform={parameter: {WHOLE_PERIOD: given}}),
    )

    (policy,) = services.called("create_policy")
    (value,) = policy["command"].parameter_values
    assert value.value == stored
    assert type(value.value) is type(stored)


@pytest.mark.parametrize(
    ("parameter", "given"),
    [
        (CTC_PARAMETER, "three thousand"),
        (CTC_PARAMETER, True),
        (BOOLEAN_PARAMETER, "yes"),
        (TEXT_PARAMETER, 5),
    ],
)
def test_create_report_refuses_a_value_of_the_wrong_type(
    parameter: str, given: Any
) -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform={parameter: {WHOLE_PERIOD: given}}),
    )

    assert parameter in message
    assert services.stored_or_started() == []


def test_create_report_refuses_a_dynamic_parameter() -> None:
    services = Services()
    dynamic_parameter = "gov.simulation.labor_supply_responses.elasticities.income"

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform={dynamic_parameter: {WHOLE_PERIOD: 0.1}}),
    )

    assert dynamic_parameter in message
    assert "dynamic" in message
    assert "does not have" not in message
    assert services.stored_or_started() == []


def test_create_report_refuses_an_unreadable_period() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(reform={CTC_PARAMETER: {"from next year": 3000}}),
    )

    assert "from next year" in message
    assert services.stored_or_started() == []


def test_create_report_refuses_an_unknown_region_before_storing() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(region_code="state/zz"),
    )

    assert "state/zz" in message
    assert "list_regions" in message
    (read,) = services.called("get_region_by_code")
    assert read["policyengine_version"] is None
    assert services.stored_or_started() == []


@pytest.mark.parametrize("older_record", ["saved_reform", "saved_household"])
def test_create_report_refuses_a_saved_record_from_the_older_system(
    older_record: str,
) -> None:
    if older_record == "saved_reform":
        services = Services(older_saved_reform=True)
        arguments = economy_report_arguments(
            reform=None, saved_reform_id=str(SAVED_USER_POLICY_ID)
        )
        older_id = SAVED_USER_POLICY_ID
    else:
        services = Services(older_saved_household=True)
        arguments = {
            "country": "us",
            "kind": "household",
            "name": "Utah adult under current law",
            "saved_household_id": str(USER_HOUSEHOLD_ID),
        }
        older_id = USER_HOUSEHOLD_ID

    message = refusal(tool_server(services), "create_report", arguments)

    assert str(older_id) in message
    assert "older system" in message
    assert services.stored_or_started() == []


def test_failed_read_during_the_wait_names_the_calculation() -> None:
    services = Services(
        calculation_read_failure=SimulationServiceUnavailableError(
            "The simulation service is unavailable"
        )
    )

    message = refusal(
        tool_server(services), "calculate_household", calculation_arguments()
    )

    assert "The simulation service is unavailable." in message
    assert str(CALCULATION_ID) in message
    assert "read_household_calculation" in message
    assert len(services.called("submit_calculation")) == 1


def test_unsaved_report_names_the_report_and_its_run() -> None:
    services = Services(user_report_failure=SQLAlchemyError("connection lost"))

    message = refusal(
        tool_server(services), "create_report", economy_report_arguments()
    )

    assert str(services.economy_report.id) in message
    assert str(NEW_RUN_ID) in message
    assert str(NEW_USER_POLICY_ID) in message
    assert len(services.called("create_report")) == 1


def test_every_tool_argument_is_described() -> None:
    server = tool_server(Services())

    tools = anyio.run(server.list_tools)

    for tool in tools:
        for argument, schema in tool.input_schema["properties"].items():
            assert schema.get("description"), (tool.name, argument)


def test_calculate_household_answers_through_the_mcp_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_mcp(monkeypatch)
    services = Services()
    services.user_types[USER_SUBJECT] = UserType.ADMIN
    application = mcp_application(**services.service_factories())

    with mcp_client(application) as client:
        answered = call_tool(client, "calculate_household", calculation_arguments())
        refused = call_tool(
            client,
            "calculate_household",
            calculation_arguments(),
            token=mcp_token(sub=STANDARD_SUBJECT),
        )

    assert answered.get("isError") is not True, answered
    assert answered["structuredContent"]["values"] == {
        "households": {
            "your household": {"household_net_income": {"2026": UTAH_NET_INCOME}}
        }
    }
    assert ADMINS_ONLY_MESSAGE in tool_error_text(refused)
    assert len(services.called("submit_calculation")) == 1

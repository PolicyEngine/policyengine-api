"""The MCP server's read tools: what they read, as whom, and what they answer."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from policyengine_api.data.v2.models import UserType
from policyengine_api.fastapi_routes.v2.mcp.read_tool_support import (
    household_report_outcome,
)
from policyengine_api.services.v2.associations.validators import (
    AssociationNotFoundError,
)
from policyengine_api.services.v2.households.types import HouseholdRead
from policyengine_api.services.v2.metadata.types import (
    MetadataPageResult,
    MetadataParameterSummary,
)
from policyengine_api.services.v2.policies.types import (
    PolicyParameterValueRead,
    PolicyRead,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdPage,
    UserHouseholdRead,
)
from policyengine_api.services.v2.user_policies.types import (
    UserPolicyPage,
    UserPolicyRead,
)
from policyengine_api.services.v2.user_reports.types import UserReportPage
from policyengine_api.services.v2.user_types.validators import (
    UserTypeCheckUnavailableError,
)
from tests.unit.credential_token_support import bearer, user_token
from tests.unit.v2.mcp_support import (
    ACCOUNT_UNAVAILABLE_MESSAGE,
    ADMINS_ONLY_MESSAGE,
    APP_URL,
    CREATED_AT,
    READ_TOOL_NAMES,
    FakeUserTypes,
    call_tool,
    configure_mcp,
    mcp_application,
    mcp_client,
    tool_error_text,
    user_report_read,
)
from tests.unit.v2.stored_report_support import (
    REPORT_ID,
    REPORT_RUN_ID,
    FakeReportService,
    report_read,
)
from tests.unit.v2.user_route_support import RecordingService

SAVED_REPORT_ID = UUID("00000000-0000-0000-0000-00000000b001")
OLDER_SAVED_REPORT_ID = UUID("00000000-0000-0000-0000-00000000b002")
SAVED_HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000c001")
HOUSEHOLD_ID = UUID("00000000-0000-0000-0000-00000000c002")
PARAMETER_ID = UUID("00000000-0000-0000-0000-00000000d001")
SAVED_REFORM_ID = UUID("00000000-0000-0000-0000-00000000e001")
OLDER_SAVED_REFORM_ID = UUID("00000000-0000-0000-0000-00000000e002")
POLICY_ID = UUID("00000000-0000-0000-0000-00000000e003")
MODEL_ID = UUID("00000000-0000-0000-0000-00000000e004")
MODEL_VERSION_ID = UUID("00000000-0000-0000-0000-00000000e005")
PARAMETER_VALUE_ID = UUID("00000000-0000-0000-0000-00000000e006")
OWNER_ID = UUID("00000000-0000-0000-0000-00000000b0aa")
CHILD_TAX_CREDIT = "gov.irs.credits.ctc.amount.base[0].amount"
RUNNING_PY_VERSION = "6.25.3"
AREA_LIST_FIELDS = (
    "constituency_impact",
    "local_authority_impact",
    "congressional_district_impact",
)
TOOL_ARGUMENTS: dict[str, dict[str, Any]] = {
    "list_saved_reports": {"country": "us"},
    "read_saved_report": {"country": "us", "saved_report_id": str(SAVED_REPORT_ID)},
    "list_saved_reforms": {"country": "us"},
    "read_saved_reform": {"country": "us", "saved_reform_id": str(SAVED_REPORT_ID)},
    "list_saved_households": {"country": "us"},
    "read_saved_household": {
        "country": "us",
        "saved_household_id": str(SAVED_HOUSEHOLD_ID),
    },
    "search_parameters": {"country": "us", "text": "child tax credit"},
    "search_variables": {"country": "us", "text": "income tax"},
}


@pytest.fixture(autouse=True)
def _mcp_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_mcp(monkeypatch)


class FakeMetadataReader:
    """Answer each catalog list with one parameter, recording each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def _page(self, name: str, *arguments: Any, **options: Any) -> MetadataPageResult:
        self.calls.append((name, arguments, options))
        return MetadataPageResult(
            policyengine_version=RUNNING_PY_VERSION,
            items=[],
            offset=options["offset"],
            limit=options["limit"],
            has_more=False,
        )

    def list_parameters(self, *arguments: Any, **options: Any) -> MetadataPageResult:
        page = self._page("list_parameters", *arguments, **options)
        page.items.append(
            MetadataParameterSummary(
                id=PARAMETER_ID,
                name="gov.irs.credits.ctc.amount.base",
                label="Child Tax Credit base amount",
                description=None,
                data_type="float",
                unit="currency-USD",
                period="year",
                economy=True,
                household=True,
            )
        )
        return page

    def list_variables(self, *arguments: Any, **options: Any) -> MetadataPageResult:
        return self._page("list_variables", *arguments, **options)

    def close(self) -> None:
        return None


def _user_reports(*associations: Any) -> RecordingService:
    def answer(name: str, arguments: dict[str, Any]) -> Any:
        if name == "list_user_reports":
            return UserReportPage(
                items=associations,
                offset=arguments["offset"],
                limit=arguments["limit"],
                has_more=False,
            )
        return associations[0]

    return RecordingService(next_result=answer)


def _user_household() -> UserHouseholdRead:
    return UserHouseholdRead(
        id=SAVED_HOUSEHOLD_ID,
        country_id="us",
        user_id=OWNER_ID,
        household_id=HOUSEHOLD_ID,
        legacy_household_id=None,
        name="Two children",
        description=None,
        archived=False,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )


def test_list_saved_reports_matches_the_user_reports_route() -> None:
    user_reports = _user_reports(
        user_report_read(id=SAVED_REPORT_ID),
        # Saved in API v1 only, and taken out of the person's lists.
        user_report_read(
            id=OLDER_SAVED_REPORT_ID, report_id=None, legacy_report_id=41, archived=True
        ),
    )
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        route = client.get(
            "/v2/user-reports",
            params={"country_id": "us"},
            headers={"Authorization": bearer(user_token())},
        )
        result = call_tool(client, "list_saved_reports", {"country": "us"})

    assert route.status_code == 200, route.text
    route_items = route.json()["result"]["items"]
    tool_items = result["structuredContent"]["items"]
    assert [item["id"] for item in tool_items] == [item["id"] for item in route_items]
    assert [item["archived"] for item in tool_items] == [False, True]
    assert [item["older_system"] for item in tool_items] == [False, True]
    assert result["structuredContent"]["next_offset"] is None
    # Both calls read the same person's associations.
    route_call, tool_call = user_reports.calls
    assert tool_call[1]["principal"] == route_call[1]["principal"]


def test_read_saved_report_reads_the_current_run() -> None:
    user_reports = _user_reports(
        user_report_read(id=SAVED_REPORT_ID, current_run_id=REPORT_RUN_ID)
    )
    reports = FakeReportService(report=report_read())
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_stored_report_service_factory=lambda: reports,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_report",
            {"country": "us", "saved_report_id": str(SAVED_REPORT_ID)},
        )

    answer = result["structuredContent"]
    assert answer["kind"] == "economy"
    assert answer["run"] == {
        "id": str(REPORT_RUN_ID),
        "status": "succeeded",
        "policyengine_version": "4.1.0",
    }
    assert reports.calls == [
        (
            "get_report",
            {"country_id": "us", "report_id": REPORT_ID, "run_id": REPORT_RUN_ID},
        )
    ]
    assert reports.requesters == [user_reports.calls[0][1]["principal"]]


def test_read_saved_report_leaves_out_area_lists() -> None:
    user_reports = _user_reports(user_report_read(id=SAVED_REPORT_ID))
    report = report_read()
    districts = report.result.congressional_district_impact.districts
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_stored_report_service_factory=lambda: FakeReportService(report=report),
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_report",
            {"country": "us", "saved_report_id": str(SAVED_REPORT_ID)},
        )

    answer = result["structuredContent"]
    assert not set(AREA_LIST_FIELDS) & set(answer["result"])
    assert answer["result"]["budget"] == report.result.model_dump(mode="json")["budget"]
    assert answer["area_counts"] == {
        "constituencies": 0,
        "local_authorities": 0,
        "congressional_districts": len(districts),
    }


def test_links_use_the_association_id() -> None:
    user_reports = _user_reports(user_report_read(id=SAVED_REPORT_ID))
    user_households = RecordingService(
        next_result=UserHouseholdPage(
            items=(_user_household(),), offset=0, limit=100, has_more=False
        )
    )
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_user_household_service_factory=lambda: user_households,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        reports = call_tool(client, "list_saved_reports", {"country": "us"})
        households = call_tool(client, "list_saved_households", {"country": "us"})

    (report,) = reports["structuredContent"]["items"]
    assert report["link"] == f"{APP_URL}/us/report/{SAVED_REPORT_ID}"
    assert report["report_id"] == str(REPORT_ID)
    (household,) = households["structuredContent"]["items"]
    assert household["link"] == f"{APP_URL}/us/households/{SAVED_HOUSEHOLD_ID}"


def test_catalog_tools_read_the_running_version() -> None:
    reader = FakeMetadataReader()
    application = mcp_application(
        v2_metadata_reader_factory=lambda: reader,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        parameters = call_tool(
            client, "search_parameters", TOOL_ARGUMENTS["search_parameters"]
        )
        variables = call_tool(
            client, "search_variables", TOOL_ARGUMENTS["search_variables"]
        )

    assert parameters["structuredContent"]["policyengine_version"] == RUNNING_PY_VERSION
    assert variables["structuredContent"]["policyengine_version"] == RUNNING_PY_VERSION
    (parameter,) = parameters["structuredContent"]["items"]
    assert parameter["name"] == "gov.irs.credits.ctc.amount.base"
    parameter_call, variable_call = reader.calls
    # None asks the reader for the .py version API v1 runs.
    assert parameter_call[1] == ("us", None)
    assert parameter_call[2]["parameter_filter"].search == "child tax credit"
    assert variable_call[1] == ("us", None)
    assert variable_call[2]["search"] == "income tax"


def test_another_users_report_is_not_found() -> None:
    user_reports = RecordingService()
    user_reports.error = AssociationNotFoundError("User report association not found")
    reports = FakeReportService()
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_stored_report_service_factory=lambda: reports,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_report",
            {"country": "us", "saved_report_id": str(SAVED_REPORT_ID)},
        )

    assert str(SAVED_REPORT_ID) in tool_error_text(result)
    assert reports.calls == []


@pytest.mark.parametrize("user_type", [UserType.STANDARD, UserType.AUTHOR, None])
def test_standard_user_is_refused(user_type: UserType | None) -> None:
    services = {
        name: RecordingService()
        for name in (
            "v2_user_report_service_factory",
            "v2_stored_report_service_factory",
            "v2_user_policy_service_factory",
            "v2_policy_service_factory",
            "v2_user_household_service_factory",
            "v2_household_service_factory",
        )
    }
    reader = FakeMetadataReader()
    user_types = FakeUserTypes(user_type)
    application = mcp_application(
        **{
            name: (lambda service=service: service)
            for name, service in services.items()
        },
        v2_metadata_reader_factory=lambda: reader,
        v2_user_type_service_factory=lambda: user_types,
    )
    with mcp_client(application) as client:
        results = {
            name: call_tool(client, name, TOOL_ARGUMENTS[name])
            for name in sorted(READ_TOOL_NAMES)
        }

    for name, result in results.items():
        assert ADMINS_ONLY_MESSAGE in tool_error_text(result), name
    assert len(user_types.principals) == len(READ_TOOL_NAMES)
    assert all(service.calls == [] for service in services.values())
    assert reader.calls == []


def _user_policy(**changes: Any) -> UserPolicyRead:
    values: dict[str, Any] = {
        "id": SAVED_REFORM_ID,
        "country_id": "us",
        "user_id": OWNER_ID,
        "policy_id": POLICY_ID,
        "legacy_policy_id": None,
        "name": "Larger child tax credit",
        "description": None,
        "baseline": None,
        "provenance": None,
        "archived": False,
        "created_at": CREATED_AT,
        "updated_at": CREATED_AT,
    }
    return UserPolicyRead(**{**values, **changes})


def test_list_saved_reforms_lists_the_persons_associations() -> None:
    user_policies = RecordingService(
        next_result=UserPolicyPage(
            items=(
                _user_policy(),
                # Saved in API v1 only.
                _user_policy(
                    id=OLDER_SAVED_REFORM_ID, policy_id=None, legacy_policy_id=7
                ),
            ),
            offset=100,
            limit=100,
            has_more=True,
        )
    )
    application = mcp_application(
        v2_user_policy_service_factory=lambda: user_policies,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client, "list_saved_reforms", {"country": "us", "offset": 100}
        )

    answer = result["structuredContent"]
    assert [item["id"] for item in answer["items"]] == [
        str(SAVED_REFORM_ID),
        str(OLDER_SAVED_REFORM_ID),
    ]
    assert [item["older_system"] for item in answer["items"]] == [False, True]
    assert answer["next_offset"] == 102
    ((name, arguments),) = user_policies.calls
    assert name == "list_user_policies"
    assert arguments["offset"] == 100
    assert arguments["limit"] == 100


def test_read_saved_reform_lists_its_parameter_values() -> None:
    user_policies = RecordingService(next_result=_user_policy())
    policies = RecordingService(
        next_result=PolicyRead(
            id=POLICY_ID,
            country_id="us",
            tax_benefit_model_id=MODEL_ID,
            tax_benefit_model_version_id=MODEL_VERSION_ID,
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
            parameter_values=(
                PolicyParameterValueRead(
                    id=PARAMETER_VALUE_ID,
                    parameter_id=PARAMETER_ID,
                    parameter_name=CHILD_TAX_CREDIT,
                    value=3000,
                    start_date=CREATED_AT,
                    end_date=None,
                ),
            ),
        )
    )
    application = mcp_application(
        v2_user_policy_service_factory=lambda: user_policies,
        v2_policy_service_factory=lambda: policies,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_reform",
            {"country": "us", "saved_reform_id": str(SAVED_REFORM_ID)},
        )

    answer = result["structuredContent"]
    assert answer["saved_reform"]["policy_id"] == str(POLICY_ID)
    assert [
        (value["parameter_name"], value["value"], value["end_date"])
        for value in answer["parameter_values"]
    ] == [(CHILD_TAX_CREDIT, 3000, None)]
    assert policies.calls == [
        ("get_policy", {"country_id": "us", "policy_id": POLICY_ID})
    ]


def test_read_saved_household_returns_its_people_and_groups() -> None:
    user_households = RecordingService(next_result=_user_household())
    households = RecordingService(
        next_result=HouseholdRead(
            id=HOUSEHOLD_ID,
            country_id="us",
            default_year=2026,
            household_data={
                "people": [{"name": "parent", "age": 40}, {"name": "child", "age": 6}],
                "tax_unit": [{"members": ["parent", "child"]}],
                "spm": {"members": ["parent", "child"]},
            },
            created_at=CREATED_AT,
            updated_at=CREATED_AT,
        )
    )
    application = mcp_application(
        v2_user_household_service_factory=lambda: user_households,
        v2_household_service_factory=lambda: households,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_household",
            {"country": "us", "saved_household_id": str(SAVED_HOUSEHOLD_ID)},
        )

    answer = result["structuredContent"]
    assert answer["saved_household"]["link"] == (
        f"{APP_URL}/us/households/{SAVED_HOUSEHOLD_ID}"
    )
    assert answer["default_year"] == 2026
    assert [person["name"] for person in answer["people"]] == ["parent", "child"]
    assert answer["groups"] == {"tax_unit": [{"members": ["parent", "child"]}]}
    assert answer["spm"] == {"members": ["parent", "child"]}
    assert households.calls == [
        ("get_household", {"country_id": "us", "household_id": HOUSEHOLD_ID})
    ]


def test_household_report_outcome_lists_only_changed_values() -> None:
    def household(net_income: float, credit: float, *, filing: str) -> dict[str, Any]:
        return {
            "households": {
                "home": {
                    "household_net_income": {"2026": net_income},
                    "members": ["parent"],
                }
            },
            "tax_units": {
                "unit": {"ctc": {"2026": credit}, "filing_status": {"2026": filing}}
            },
        }

    outcome = household_report_outcome(
        household(50000.0, 2000.0, filing="single"),
        # Within the tolerance, so not a change.
        household(50000.0000001, 3000.0, filing="single"),
    )

    changes = [
        (value.variable, value.baseline, value.reform)
        for value in outcome.changed_values
    ]
    assert changes == [("ctc", 2000.0, 3000.0)]
    assert [
        (value.group, value.member, value.period, value.baseline)
        for value in outcome.household_net_income
    ] == [("households", "home", "2026", 50000.0)]


def test_household_report_outcome_of_the_baseline_alone_changes_nothing() -> None:
    baseline = {"households": {"home": {"household_net_income": {"2026": 1.0}}}}

    outcome = household_report_outcome(baseline, None)

    assert outcome.changed_values == []
    (net_income,) = outcome.household_net_income
    assert (net_income.baseline, net_income.reform) == (1.0, None)


class UnavailableUserTypes:
    """Fail the user type check as a database that can't be read does."""

    def require_minimum_user_type(
        self, *, principal: object, minimum: UserType
    ) -> UserType:
        msg = "the user database could not be read"
        raise UserTypeCheckUnavailableError(msg)


def test_account_that_cant_be_checked_is_a_tool_error() -> None:
    user_reports = RecordingService()
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_user_type_service_factory=UnavailableUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(client, "list_saved_reports", {"country": "us"})

    assert ACCOUNT_UNAVAILABLE_MESSAGE in tool_error_text(result)
    assert user_reports.calls == []


def test_saved_report_of_the_older_system_reads_the_association_alone() -> None:
    user_reports = _user_reports(
        user_report_read(id=OLDER_SAVED_REPORT_ID, report_id=None, legacy_report_id=41)
    )
    reports = FakeReportService(report=report_read())
    application = mcp_application(
        v2_user_report_service_factory=lambda: user_reports,
        v2_stored_report_service_factory=lambda: reports,
        v2_user_type_service_factory=FakeUserTypes,
    )
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "read_saved_report",
            {"country": "us", "saved_report_id": str(OLDER_SAVED_REPORT_ID)},
        )

    answer = result["structuredContent"]
    assert answer["saved_report"]["older_system"] is True
    assert answer["saved_report"]["link"] == (
        f"{APP_URL}/us/report/{OLDER_SAVED_REPORT_ID}"
    )
    assert (answer["kind"], answer["run"], answer["result"]) == (None, None, None)
    assert reports.calls == []

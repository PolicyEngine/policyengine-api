"""The MCP server's read tools: what they read, as whom, and what they answer."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from policyengine_api.data.v2.models import UserType
from policyengine_api.services.v2.associations.validators import (
    AssociationNotFoundError,
)
from policyengine_api.services.v2.metadata.types import (
    MetadataPageResult,
    MetadataParameterSummary,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdPage,
    UserHouseholdRead,
)
from policyengine_api.services.v2.user_reports.types import UserReportPage
from tests.unit.credential_token_support import bearer, user_token
from tests.unit.v2.mcp_support import (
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
        user_id=UUID("00000000-0000-0000-0000-00000000b0aa"),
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

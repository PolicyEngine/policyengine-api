"""Tests for the MCP server's household calculation and region tools.

``calculate_household``, ``read_household_calculation`` and
``list_regions``, and what every calculation tool shares: the admin
refusal, the .py version each answer gives, the argument descriptions,
and the call through the MCP route. The stand-ins are in
``tests.unit.v2.mcp_calculation_support``.
"""

from __future__ import annotations

import json
from typing import Any

import anyio
import pytest
from policyengine_api.fastapi_routes.v2.mcp.calculation_tool_support import (
    CalculationWait,
)
from policyengine_api.fastapi_routes.v2.mcp.token_support import MCP_ADMINS_ONLY_MESSAGE

from policyengine_api.constants import POLICYENGINE_VERSION
from policyengine_api.data.v2.models import UserType
from policyengine_api.services.v2.household_calculations.types import (
    InlineHouseholdCalculationInput,
)
from policyengine_api.services.v2.simulation_service.types import (
    SimulationServiceUnavailableError,
)
from tests.unit.credential_token_support import USER_SUBJECT
from tests.unit.v2.mcp_calculation_support import (
    ALL_TOOLS,
    AUTHOR_SUBJECT,
    CALCULATION_ID,
    CTC_REFORM,
    STANDARD_SUBJECT,
    UNSTORED_SUBJECT,
    UTAH_ADULT,
    UTAH_NET_INCOME,
    FakeClock,
    Services,
    calculation_arguments,
    calculation_read,
    call,
    economy_report_arguments,
    economy_report_read,
    refusal,
    tool_server,
)
from tests.unit.v2.mcp_support import (
    ADMINS_ONLY_MESSAGE,
    call_tool,
    configure_mcp,
    mcp_application,
    mcp_client,
    mcp_token,
    tool_error_text,
)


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
    reads = (
        services.called("list_parameters")
        + services.called("list_parameter_values")
        + services.called("get_model_by_country")
        + services.called("get_region_by_code")
    )
    assert reads
    for read_call in reads:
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

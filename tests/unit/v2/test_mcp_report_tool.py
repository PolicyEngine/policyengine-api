"""Tests for the MCP server's ``create_report`` tool.

It saves a society-wide or household report for the signed-in person,
and a new reform when it is given one, refusing what doesn't fit before
anything is stored. The stand-ins are in
``tests.unit.v2.mcp_calculation_support``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError

from policyengine_api.services.v2.simulation_service.types import (
    EconomyReportCreationInput,
    HouseholdReportCreationInput,
    PolicyChoice,
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.stored_reports.validators import (
    CreatedReportUnreadableError,
    ReportRunNotRecordedError,
)
from tests.unit.v2.mcp_calculation_support import (
    ADMIN_SUBJECT,
    APP_URL,
    BOOLEAN_PARAMETER,
    CREATED_REPORT_ID,
    CTC_PARAMETER,
    CTC_REFORM,
    FLOAT64_PARAMETER,
    HOUSEHOLD_ID,
    MODEL_ID,
    NEW_POLICY_ID,
    NEW_RUN_ID,
    NEW_USER_POLICY_ID,
    NONE_TYPE_PARAMETER,
    NONE_TYPE_PARAMETER_ID,
    NULL_ONLY_PARAMETER,
    PARAMETER_ID,
    SAVED_POLICY_ID,
    SAVED_USER_POLICY_ID,
    TEXT_PARAMETER,
    USER_HOUSEHOLD_ID,
    USER_REPORT_ID,
    WHOLE_PERIOD,
    Services,
    call,
    economy_report_arguments,
    refusal,
    tool_server,
)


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
    assert saved_reform.provenance.source == "chat"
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
    # The service sets last_run_at from the person's recorded request.
    assert association.last_run_at is None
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
        (FLOAT64_PARAMETER, "7000", 7000),
        (FLOAT64_PARAMETER, 7000.0, 7000),
        (NONE_TYPE_PARAMETER, "0.05", 0.05),
        (NONE_TYPE_PARAMETER, "inf", "Infinity"),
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
        (FLOAT64_PARAMETER, True),
        (NONE_TYPE_PARAMETER, "a lot"),
        (NULL_ONLY_PARAMETER, 5),
        (CTC_PARAMETER, "\u0661\u0662\u0663"),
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


def test_unsaved_report_names_the_report_and_its_run() -> None:
    services = Services(user_report_failure=SQLAlchemyError("connection lost"))

    message = refusal(
        tool_server(services), "create_report", economy_report_arguments()
    )

    assert str(services.economy_report.id) in message
    assert str(NEW_RUN_ID) in message
    assert str(NEW_USER_POLICY_ID) in message
    assert "try again" not in message
    assert len(services.called("create_report")) == 1


@pytest.mark.parametrize(
    "failure",
    [
        CreatedReportUnreadableError(
            report_id=CREATED_REPORT_ID, run_id=NEW_RUN_ID, country_id="us"
        ),
        ReportRunNotRecordedError(
            report_id=CREATED_REPORT_ID, run_id=NEW_RUN_ID, country_id="us"
        ),
    ],
    ids=["unreadable", "run_not_recorded"],
)
def test_created_report_the_service_couldnt_answer_is_saved(
    failure: Exception,
) -> None:
    services = Services(report_failure=failure)

    answer = call(tool_server(services), "create_report", economy_report_arguments())

    (user_report,) = services.called("create_user_report")
    association = user_report["association_input"]
    assert association.report_id == CREATED_REPORT_ID
    assert association.current_run_id == NEW_RUN_ID
    assert association.user_policy_id == NEW_USER_POLICY_ID
    assert answer["link"] == f"{APP_URL}/us/report/{USER_REPORT_ID}"
    assert answer["report_id"] == str(CREATED_REPORT_ID)
    assert answer["run_id"] == str(NEW_RUN_ID)
    assert answer["status"] is None
    assert answer["policyengine_version"] is None


def test_create_report_refuses_a_year_the_catalog_lacks() -> None:
    services = Services()

    message = refusal(
        tool_server(services),
        "create_report",
        economy_report_arguments(year=2040),
    )

    assert "2040" in message
    assert "2024" in message
    assert "2036" in message
    assert services.stored_or_started() == []


def test_create_report_reads_every_page_of_the_catalog() -> None:
    # One item a page: the first page of the second parameter's current-law
    # values holds only null, so stopping there would refuse 0.05.
    services = Services(catalog_page_size=1)

    call(
        tool_server(services),
        "create_report",
        economy_report_arguments(
            reform={
                CTC_PARAMETER: {WHOLE_PERIOD: "3000"},
                NONE_TYPE_PARAMETER: {WHOLE_PERIOD: "0.05"},
            }
        ),
    )

    parameter_reads = services.called("list_parameters")
    value_reads = services.called("list_parameter_values")
    assert [read["offset"] for read in parameter_reads] == [0, 1]
    assert [read["offset"] for read in value_reads] == [0, 1, 2, 3]
    (policy,) = services.called("create_policy")
    stored = {
        value.parameter_id: value.value for value in policy["command"].parameter_values
    }
    assert stored == {PARAMETER_ID: 3000, NONE_TYPE_PARAMETER_ID: 0.05}


def test_report_whose_run_didnt_start_is_named() -> None:
    # The report service created the report, then couldn't start its run:
    # its 503 names only the report, which has no run to save for the person.
    services = Services(
        report_failure=SimulationServiceUnavailableError(
            "The simulation service is unavailable (503 service_unavailable).",
            created_record_id=CREATED_REPORT_ID,
        )
    )

    message = refusal(
        tool_server(services), "create_report", economy_report_arguments()
    )

    assert (
        f"Report {CREATED_REPORT_ID} was created, but its run didn't start, "
        "so it isn't saved for you." in message
    )
    assert (
        f"The new reform stays saved as saved reform {NEW_USER_POLICY_ID}: "
        "pass it as saved_reform_id to try again." in message
    )
    assert services.called("create_user_report") == []

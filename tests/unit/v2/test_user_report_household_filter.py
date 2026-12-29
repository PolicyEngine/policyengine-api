"""Listing the user-report associations that include one of a person's saved households.

``GET /v2/user-reports?user_household_id=…`` lists the owner's user-report
associations that include that user-household association: those naming a
household report calculated for its household, and the society-wide ones
it is linked to (``user_report_user_households``). The routes run the real
services on SQLite's copy of the v2 schema, with the link tests' records;
household reports are stored as the simulation service would store them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from policyengine_api.query_parameters import (
    DuplicateScalarQueryParameterError,
    UserReportCollectionQuery,
    parse_query_items,
)
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdPolicyChoice,
    HouseholdReportCreationInput,
)
from policyengine_api.services.v2.user_households.database_session import (
    UserHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_households.services import (
    V2UserHouseholdService,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdCreateFields,
)
from policyengine_api.services.v2.user_report_households.database_session import (
    UserReportHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_report_households.services import (
    V2UserReportHouseholdService,
)
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import (
    UserReportCreateFields,
    UserReportPage,
    UserReportUpdateInput,
)
from tests.unit.v2.sqlite_report_rows import report_service
from tests.unit.v2.test_user_report_household_service import (
    LinkStore,
    client_for,
    linked_item,
    store_reports,
    stored_household,
    user_household,
    user_report,
)
from tests.unit.v2.user_report_household_support import (
    StoringHouseholdReportCreator,
)
from tests.unit.v2.user_route_support import RecordingService, user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    BOB,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from fastapi.testclient import TestClient
    from httpx import Response

USER_REPORTS = "/v2/user-reports"
# A server holding the team-report permission.
TEAM_SERVER = TeamReportPrincipal(client_id="AllowedServerClient0000000000001")


@pytest.fixture
def filter_store() -> Iterator[LinkStore]:
    """Yield the link tests' store, built as their ``link_store`` fixture builds it."""
    with v2_store() as store:
        reports, model_id, version_id = store_reports(store)
        creator = StoringHouseholdReportCreator(
            store_sessions=store.sessions,
            reads=report_service(store.sessions),
            model_id=model_id,
            version_id=version_id,
        )
        households = V2HouseholdService(HouseholdDatabaseSession(store.sessions))
        yield LinkStore(
            store=store,
            reports=reports,
            creator=creator,
            links=V2UserReportHouseholdService(
                UserReportHouseholdDatabaseSession(store.sessions),
                reports=creator,
                households=households,
            ),
            user_reports=V2UserReportService(
                UserReportDatabaseSession(store.sessions), default_legacy_references()
            ),
            user_households=V2UserHouseholdService(
                UserHouseholdDatabaseSession(store.sessions)
            ),
            households=households,
        )


def household_report(
    filter_store: LinkStore,
    household_id: UUID,
    *,
    with_reform: bool = True,
) -> UUID:
    """Store a US household report of this household; return the report's ID.

    Without a reform it is a report of current law alone. Identical requests
    join one report, as the simulation service's do.
    """
    store = filter_store.store
    return filter_store.creator.create_report(
        HouseholdReportCreationInput(
            kind="household",
            country_id="us",
            household_id=household_id,
            baseline=HouseholdPolicyChoice(policy_id=None, dynamic_id=store.dynamic_id),
            reform=(
                HouseholdPolicyChoice(policy_id=store.policy_id, dynamic_id=None)
                if with_reform
                else None
            ),
        )
    ).id


def uk_household_report(filter_store: LinkStore) -> UUID:
    """Store a UK household report of the store's UK household; return its ID."""
    store = filter_store.store
    return filter_store.creator.create_report(
        HouseholdReportCreationInput(
            kind="household",
            country_id="uk",
            household_id=store.uk_household_id,
            baseline=HouseholdPolicyChoice(
                policy_id=None, dynamic_id=store.uk_dynamic_id
            ),
            reform=None,
        )
    ).id


def team_report(filter_store: LinkStore, report_id: UUID) -> UUID:
    """Store the team server's team report naming ``report_id``; return its ID."""
    return filter_store.user_reports.create_user_report(
        principal=TEAM_SERVER,
        association_input=UserReportCreateFields(country_id="us", report_id=report_id),
    ).id


def filtered(
    client: TestClient,
    user_household_id: UUID,
    *,
    country_id: str = "us",
    page: str = "",
) -> Response:
    return client.get(
        f"{USER_REPORTS}?country_id={country_id}"
        f"&user_household_id={user_household_id}{page}"
    )


def listed_ids(
    client: TestClient, user_household_id: UUID, *, country_id: str = "us"
) -> list[str]:
    """Return the IDs the household filter lists, in the order it lists them."""
    response = filtered(client, user_household_id, country_id=country_id)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["result"]["items"]]


def empty_page_service() -> RecordingService:
    """Return a user-report service that answers every list with an empty page."""
    return RecordingService(
        lambda _name, arguments: UserReportPage(
            items=(),
            offset=arguments["offset"],
            limit=arguments["limit"],
            has_more=False,
        )
    )


def test_the_household_filter_lists_household_reports_of_its_household(
    filter_store: LinkStore,
) -> None:
    """Each association naming the household's household report is listed.

    So is a report of current law alone, which has no reform simulation, and
    an archived association, as the list without the filter lists it; another
    saved household naming the same household lists the same reports.
    """
    household_id = stored_household(filter_store)
    saved_household = user_household(filter_store, household_id)
    same_household_saved_again = user_household(filter_store, household_id)
    reform_report = user_report(
        filter_store, household_report(filter_store, household_id)
    )
    other_household_id = stored_household(filter_store, {"age": {"2026": 41}})
    user_report(filter_store, household_report(filter_store, other_household_id))
    user_report(filter_store, filter_store.reports.economy_id)
    current_law_report = user_report(
        filter_store, household_report(filter_store, household_id, with_reform=False)
    )
    filter_store.user_reports.patch_user_report(
        principal=ALICE,
        country_id="us",
        association_id=current_law_report,
        association_input=UserReportUpdateInput(archived=True),
    )
    client = client_for(filter_store)

    response = filtered(client, saved_household)

    assert response.status_code == 200, response.text
    everything = client.get(f"{USER_REPORTS}?country_id=us").json()["result"]
    assert response.json()["result"] == {
        **everything,
        "items": [
            item
            for item in everything["items"]
            if item["id"] in {str(reform_report), str(current_law_report)}
        ],
    }
    assert [
        (item["id"], item["archived"]) for item in response.json()["result"]["items"]
    ] == [(str(reform_report), False), (str(current_law_report), True)]
    assert listed_ids(client, same_household_saved_again) == [
        str(reform_report),
        str(current_law_report),
    ]


def test_the_household_filter_lists_society_wide_reports_linked_to_it(
    filter_store: LinkStore,
) -> None:
    """Each society-wide association the saved household is linked to is listed once.

    The household reports the links calculate belong to the links, not to
    any user-report association, so they add nothing to the list.
    """
    saved_household = user_household(filter_store, stored_household(filter_store))
    economy_report = user_report(filter_store, filter_store.reports.economy_id)
    user_report(filter_store, filter_store.reports.later_economy_id)
    budget_window = user_report(
        filter_store, filter_store.reports.window_id, budget_window_years=3
    )
    client = client_for(filter_store)
    linked_item(client, economy_report, saved_household)
    linked_item(client, budget_window, saved_household, year=2026)
    linked_item(client, budget_window, saved_household, year=2027, copy_into_year=True)

    assert listed_ids(client, saved_household) == [
        str(economy_report),
        str(budget_window),
    ]


def test_the_household_filter_leaves_out_other_reports(
    filter_store: LinkStore,
) -> None:
    household_id = stored_household(filter_store)
    saved_household = user_household(filter_store, household_id)
    other_household_id = stored_household(filter_store, {"age": {"2026": 41}})
    other_saved_household = user_household(filter_store, other_household_id)
    its_household_report = household_report(filter_store, household_id)
    included = user_report(filter_store, its_household_report)
    # Alice's other reports: another household's, a society-wide report
    # linked only to that household, one linked to nothing, and an API v1
    # report.
    user_report(filter_store, household_report(filter_store, other_household_id))
    linked_elsewhere = user_report(filter_store, filter_store.reports.economy_id)
    linked_item(client_for(filter_store), linked_elsewhere, other_saved_household)
    user_report(filter_store, filter_store.reports.later_economy_id)
    user_report(filter_store, None)
    # Bob's report of the same household, and a team report of it.
    user_household(filter_store, household_id, principal=BOB)
    user_report(filter_store, its_household_report, principal=BOB)
    team_report(filter_store, its_household_report)
    # Alice's saved household naming only an API v1 household, which names
    # no household that a household report could calculate.
    api_v1_saved_household = user_household(filter_store, None)
    # Alice's UK household and its report.
    uk_saved_household = filter_store.user_households.create_user_household(
        principal=ALICE,
        association_input=UserHouseholdCreateFields(
            country_id="uk", household_id=filter_store.store.uk_household_id
        ),
    ).id
    uk_report = filter_store.user_reports.create_user_report(
        principal=ALICE,
        association_input=UserReportCreateFields(
            country_id="uk", report_id=uk_household_report(filter_store)
        ),
    ).id
    client = client_for(filter_store)

    assert listed_ids(client, saved_household) == [str(included)]
    assert listed_ids(client, api_v1_saved_household) == []
    assert listed_ids(client, saved_household, country_id="uk") == []
    assert listed_ids(client, uk_saved_household) == []
    assert listed_ids(client, uk_saved_household, country_id="uk") == [str(uk_report)]


def test_the_household_filter_for_another_persons_household_lists_nothing(
    filter_store: LinkStore,
) -> None:
    """Another person's saved household, or an unknown ID, answers an empty page.

    Alice has a report of the very household Bob saved, so a filter that
    didn't check whose saved household it was would list it.
    """
    household_id = stored_household(filter_store)
    user_report(filter_store, household_report(filter_store, household_id))
    bobs_saved_household = user_household(filter_store, household_id, principal=BOB)
    bobs_economy_report = user_report(
        filter_store, filter_store.reports.economy_id, principal=BOB
    )
    bob = client_for(filter_store, BOB)
    linked_item(bob, bobs_economy_report, bobs_saved_household)
    bobs_household_report = user_report(
        filter_store,
        household_report(filter_store, household_id, with_reform=False),
        principal=BOB,
    )
    alice = client_for(filter_store)

    responses = [
        filtered(alice, bobs_saved_household),
        filtered(alice, uuid4()),
    ]

    assert [response.status_code for response in responses] == [200, 200]
    assert [response.json()["result"] for response in responses] == [
        {"items": [], "offset": 0, "limit": 100, "has_more": False}
    ] * 2
    assert listed_ids(bob, bobs_saved_household) == [
        str(bobs_economy_report),
        str(bobs_household_report),
    ]


def test_the_household_filter_keeps_the_page_order_and_limit(
    filter_store: LinkStore,
) -> None:
    household_id = stored_household(filter_store)
    saved_household = user_household(filter_store, household_id)
    client = client_for(filter_store)
    economy_report = user_report(filter_store, filter_store.reports.economy_id)
    linked_item(client, economy_report, saved_household)
    user_report(filter_store, filter_store.reports.later_economy_id)
    reform_report = user_report(
        filter_store, household_report(filter_store, household_id)
    )
    user_report(filter_store, None)
    current_law_report = user_report(
        filter_store, household_report(filter_store, household_id, with_reform=False)
    )

    first_page = filtered(client, saved_household, page="&limit=2")
    second_page = filtered(client, saved_household, page="&offset=2&limit=2")
    # Both filters hold: the API v1 report's association isn't linked to the
    # saved household, and the household's reports name no API v1 report.
    both_filters = filtered(client, saved_household, page="&legacy_report_id=615")

    assert [first_page.status_code, second_page.status_code] == [200, 200]
    pages: list[dict[str, Any]] = [
        page.json()["result"] for page in (first_page, second_page)
    ]
    assert [[item["id"] for item in page["items"]] for page in pages] == [
        [str(economy_report), str(reform_report)],
        [str(current_law_report)],
    ]
    assert [(page["offset"], page["limit"], page["has_more"]) for page in pages] == [
        (0, 2, True),
        (2, 2, False),
    ]
    assert both_filters.status_code == 200, both_filters.text
    assert both_filters.json()["result"]["items"] == []


@pytest.mark.parametrize("malformed_id", ["not-a-uuid", "12345"])
def test_the_household_filter_refuses_a_malformed_id(malformed_id: str) -> None:
    service = empty_page_service()
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=lambda: service
    )

    response = client.get(
        f"{USER_REPORTS}?country_id=us&user_household_id={malformed_id}"
    )

    assert response.status_code == 422, response.text
    assert service.calls == []
    with pytest.raises(ValidationError) as raised:
        parse_query_items(
            UserReportCollectionQuery,
            [("country_id", "us"), ("user_household_id", malformed_id)],
        )
    [error] = raised.value.errors()
    assert (error["loc"], error["type"]) == (("user_household_id",), "uuid_parsing")


def test_the_household_filter_refuses_a_repeated_value() -> None:
    service = empty_page_service()
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=lambda: service
    )
    first_id, second_id = uuid4(), uuid4()

    responses = [
        client.get(
            f"{USER_REPORTS}?country_id=us"
            f"&user_household_id={first}&user_household_id={second}"
        )
        for first, second in ((first_id, first_id), (first_id, second_id))
    ]

    assert [response.status_code for response in responses] == [422, 422]
    assert service.calls == []
    # Both refusals are ValueErrors; only a declared parameter is refused as
    # repeated rather than as unknown.
    with pytest.raises(ValueError, match="user_household_id") as raised:
        parse_query_items(
            UserReportCollectionQuery,
            [
                ("country_id", "us"),
                ("user_household_id", str(first_id)),
                ("user_household_id", str(second_id)),
            ],
        )
    assert isinstance(raised.value, DuplicateScalarQueryParameterError)
    assert raised.value.parameter_name == "user_household_id"


def test_the_openapi_document_declares_the_household_filter() -> None:
    client, _flask_calls = user_route_client(
        v2_user_report_service_factory=empty_page_service
    )

    document = client.get("/v2/openapi.json").json()

    operation = document["paths"][USER_REPORTS]["get"]
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
    assert "user_household_id" in parameters
    household_filter = parameters["user_household_id"]
    assert household_filter["in"] == "query"
    assert household_filter["required"] is False
    uuid_schema, null_schema = household_filter["schema"]["anyOf"]
    assert (uuid_schema["type"], uuid_schema["format"]) == ("string", "uuid")
    assert null_schema == {"type": "null"}
    assert "society-wide" in household_filter["description"]
    assert "user_household_id" in operation["description"]

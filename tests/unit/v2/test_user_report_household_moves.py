"""Household links move with the association a PATCH changes.

``PATCH /v2/user-reports/{id}`` naming another report moves each of the
user-report association's links to a household report of the same household
under the new report's policies and dynamics, or of its copy into the new
report's first year when the new report doesn't calculate the link's year. ``PATCH
/v2/user-households/{id}`` naming another household moves each of the
user-household association's links to a household report of the new
household, or of its copy into the link's year, under the policies and
dynamics of the link's own report. Each new household report calculates the
variables the link's current run calculated. The routes run the real
services on SQLite's copy of the v2 schema, with
``StoringHouseholdReportCreator`` in place of the simulation service.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from policyengine_api.data.v2.models import (
    Household,
    Report,
    ReportRun,
    TaxBenefitModelVersion,
)
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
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
    UserHouseholdUpdateInput,
)
from policyengine_api.services.v2.user_report_households.database_session import (
    UserReportHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_report_households.services import (
    V2UserReportHouseholdService,
)
from policyengine_api.services.v2.user_report_households.types import (
    UserReportHouseholdUpdateInput,
)
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import UserReportUpdateInput
from tests.unit.v2.sqlite_report_rows import report_service
from tests.unit.v2.test_user_report_household_service import (
    COUNTRY,
    LinkStore,
    SideToStore,
    UnavailableReports,
    household_stored_without_validation,
    linked_item,
    listed,
    shared_household,
    shared_households,
    store_reports,
    store_society_wide_report,
    stored_household,
    user_household,
    user_report,
)
from tests.unit.v2.user_report_household_support import (
    StoringHouseholdReportCreator,
    us_household_document,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from httpx import Response

    from policyengine_api.services.v2.identity.types import AccountPrincipal


@pytest.fixture
def move_store() -> Iterator[LinkStore]:
    """Yield the link tests' store, with PATCH services that can move links."""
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
                UserReportDatabaseSession(store.sessions),
                default_legacy_references(),
                reports=creator,
                households=households,
            ),
            user_households=V2UserHouseholdService(
                UserHouseholdDatabaseSession(store.sessions),
                reports=creator,
                households=households,
            ),
            households=households,
        )


def client_for(
    move_store: LinkStore,
    *,
    principal: AccountPrincipal = ALICE,
    user_reports: V2UserReportService | None = None,
    user_households: V2UserHouseholdService | None = None,
) -> TestClient:
    """Return a client of the user routes; the PATCH services may be replaced."""
    client, _flask_calls = user_route_client(
        require_user=lambda: principal,
        v2_user_report_household_service_factory=lambda: move_store.links,
        v2_user_report_service_factory=lambda: user_reports or move_store.user_reports,
        v2_user_household_service_factory=(
            lambda: user_households or move_store.user_households
        ),
    )
    return client


def patch_user_report(
    client: TestClient, user_report_id: UUID, **fields: Any
) -> Response:
    return client.patch(f"/v2/user-reports/{user_report_id}{COUNTRY}", json=fields)


def patch_user_household(
    client: TestClient, user_household_id: UUID, **fields: Any
) -> Response:
    return client.patch(
        f"/v2/user-households/{user_household_id}{COUNTRY}", json=fields
    )


def named_report(client: TestClient, user_report_id: UUID) -> str | None:
    response = client.get(f"/v2/user-reports/{user_report_id}{COUNTRY}")
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]["report_id"]


def named_household(client: TestClient, user_household_id: UUID) -> str | None:
    response = client.get(f"/v2/user-households/{user_household_id}{COUNTRY}")
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]["household_id"]


def links_by_id(client: TestClient, user_report_id: UUID) -> dict[str, dict[str, Any]]:
    response = listed(client, user_report_id)
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["result"]["items"]}


def requests_by_household(
    move_store: LinkStore,
) -> dict[UUID, HouseholdReportCreationInput]:
    """Return the household reports requested, by household; each is for Alice."""
    assert all(requester == ALICE for _input, requester in move_store.creator.requests)
    return {
        report_input.household_id: report_input
        for report_input, _requester in move_store.creator.requests
    }


def economy_sides(move_store: LinkStore) -> dict[str, Any]:
    """Return the economy reports' baseline and reform policies and dynamics."""
    store = move_store.store
    return {
        "baseline": HouseholdPolicyChoice(policy_id=None, dynamic_id=store.dynamic_id),
        "reform": HouseholdPolicyChoice(
            policy_id=store.policy_id, dynamic_id=store.other_dynamic_id
        ),
    }


def household_report(
    household_id: UUID,
    *,
    sides: dict[str, Any],
    variables: list[str] | None,
) -> HouseholdReportCreationInput:
    return HouseholdReportCreationInput(
        kind="household",
        country_id="us",
        household_id=household_id,
        variables=variables,
        **sides,
    )


def assert_moved(
    move_store: LinkStore,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    household_id: UUID | str,
    year: int | None = None,
) -> None:
    """Check that the link names a new household report of ``household_id``.

    It is for ``year``, or keeps its year when that is None.
    """
    assert after["id"] == before["id"]
    assert (after["user_report_id"], after["user_household_id"], after["year"]) == (
        before["user_report_id"],
        before["user_household_id"],
        before["year"] if year is None else year,
    )
    assert after["household_id"] == str(household_id)
    assert after["report_id"] != before["report_id"]
    assert after["report_id"] in {
        str(report_id) for report_id in move_store.creator.report_ids
    }
    with move_store.sessions() as session:
        run = session.get(ReportRun, UUID(after["current_run_id"]))
        assert run is not None
        assert str(run.report_id) == after["report_id"]


# PATCH /v2/user-reports/{id} naming another report.


def test_naming_another_report_moves_each_link_to_a_household_report_under_it(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.baseline_only_id)
    client = client_for(move_store)
    first_household_id = stored_household(move_store)
    second_household_id = stored_household(move_store, {"age": {"2026": 41}})
    listed_variables = linked_item(
        client,
        user_report_id,
        user_household(move_store, first_household_id),
        variables=["household_net_income", "employment_income"],
    )
    every_variable = linked_item(
        client, user_report_id, user_household(move_store, second_household_id)
    )
    move_store.creator.requests.clear()

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.economy_id)
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["report_id"] == str(reports.economy_id)
    sides = economy_sides(move_store)
    assert requests_by_household(move_store) == {
        first_household_id: household_report(
            first_household_id,
            sides=sides,
            variables=["employment_income", "household_net_income"],
        ),
        second_household_id: household_report(
            second_household_id, sides=sides, variables=None
        ),
    }
    moved = links_by_id(client, user_report_id)
    assert set(moved) == {listed_variables["id"], every_variable["id"]}
    assert_moved(
        move_store,
        listed_variables,
        moved[listed_variables["id"]],
        household_id=first_household_id,
    )
    assert_moved(
        move_store,
        every_variable,
        moved[every_variable["id"]],
        household_id=second_household_id,
    )


def test_a_link_moves_with_the_household_its_report_calculates(
    move_store: LinkStore,
) -> None:
    """A link to a copy into its year keeps the copy, and keeps its year."""
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_report_id = user_report(move_store, reports.later_economy_id)
    client = client_for(move_store)
    item = linked_item(
        client,
        user_report_id,
        user_household(move_store, household_id),
        copy_into_year=True,
    )
    copy_id = UUID(item["household_id"])
    move_store.creator.requests.clear()

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.window_id),
        budget_window_years=3,
    )

    assert response.status_code == 200, response.text
    assert copy_id != household_id
    assert requests_by_household(move_store) == {
        copy_id: household_report(
            copy_id, sides=economy_sides(move_store), variables=None
        )
    }
    [moved] = links_by_id(client, user_report_id).values()
    assert (moved["year"], moved["household_id"]) == (2027, str(copy_id))


def household_copy(move_store: LinkStore, household_id: UUID | str) -> Household:
    """Return the stored household a link's household report calculates."""
    with move_store.sessions() as session:
        household = session.get(Household, UUID(str(household_id)))
        assert household is not None
        return household


def person_values(household: Household) -> dict[str, Any]:
    return household.household_data["people"][0]["values"]


def later_window(move_store: LinkStore) -> UUID:
    """Store a budget window of 2027 to 2029, like the 2026 to 2028 one."""
    with move_store.sessions.begin() as session:
        window = session.get(Report, move_store.reports.window_id)
        version = session.get(TaxBenefitModelVersion, move_store.creator.version_id)
        assert window is not None
        assert window.dataset_id is not None
        assert version is not None
        return store_society_wide_report(
            session,
            version,
            window.dataset_id,
            year=2027,
            baseline=SideToStore(
                policy_id=None, dynamic_id=move_store.store.dynamic_id
            ),
            reform=SideToStore(
                policy_id=move_store.store.policy_id,
                dynamic_id=move_store.store.other_dynamic_id,
            ),
            budget_window_size=3,
        )[0]


@pytest.mark.parametrize("new_report_is_a_window", [False, True])
def test_a_link_whose_year_the_new_report_lacks_moves_to_its_first_year(
    move_store: LinkStore, *, new_report_is_a_window: bool
) -> None:
    """Its household report calculates a copy of the household in that year.

    The copy has the same amounts, and the saved household and its
    user-household association stay as they were.
    """
    reports = move_store.reports
    household_id = stored_household(
        move_store, {"age": {"2026": 40}, "employment_income": {"2026": 30_000}}
    )
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    item = linked_item(
        client, user_report_id, user_household_id, variables=["household_net_income"]
    )
    move_store.creator.requests.clear()
    new_report_id = (
        later_window(move_store) if new_report_is_a_window else reports.later_economy_id
    )

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(new_report_id),
        budget_window_years=3 if new_report_is_a_window else None,
    )

    assert response.status_code == 200, response.text
    assert named_report(client, user_report_id) == str(new_report_id)
    [moved] = links_by_id(client, user_report_id).values()
    copy_id = UUID(moved["household_id"])
    assert copy_id != household_id
    assert_moved(move_store, item, moved, household_id=copy_id, year=2027)
    assert requests_by_household(move_store) == {
        copy_id: household_report(
            copy_id,
            sides=economy_sides(move_store),
            variables=["household_net_income"],
        )
    }
    copied = household_copy(move_store, copy_id)
    assert copied.default_year == 2027
    assert person_values(copied) == {
        "age": {"2027": 40},
        "employment_income": {"2027": 30_000},
    }
    assert named_household(client, user_household_id) == str(household_id)
    saved = household_copy(move_store, household_id)
    assert saved.default_year == 2026
    assert person_values(saved) == {
        "age": {"2026": 40},
        "employment_income": {"2026": 30_000},
    }


def test_a_link_to_a_copy_moves_back_to_the_saved_household_in_its_own_year(
    move_store: LinkStore,
) -> None:
    """The copy into the saved household's year is that household, stored once."""
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_report_id = user_report(move_store, reports.window_id, budget_window_years=3)
    client = client_for(move_store)
    item = linked_item(
        client,
        user_report_id,
        user_household(move_store, household_id),
        year=2028,
        copy_into_year=True,
    )
    assert item["household_id"] != str(household_id)

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.economy_id),
        budget_window_years=None,
    )

    assert response.status_code == 200, response.text
    [moved] = links_by_id(client, user_report_id).values()
    assert_moved(move_store, item, moved, household_id=household_id, year=2026)


def test_only_the_links_whose_year_the_new_report_lacks_change_year(
    move_store: LinkStore,
) -> None:
    """Each household moved to the new report's year gets a copy of its own."""
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.window_id, budget_window_years=3)
    client = client_for(move_store)
    kept_household_id = stored_household(
        move_store, {"age": {"2027": 50}}, default_year=2027
    )
    kept = linked_item(
        client,
        user_report_id,
        user_household(move_store, kept_household_id),
        year=2027,
    )
    moving = {
        age: linked_item(
            client,
            user_report_id,
            user_household(
                move_store, stored_household(move_store, {"age": {"2026": age}})
            ),
            year=2026,
        )
        for age in (40, 41)
    }

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.later_economy_id),
        budget_window_years=None,
    )

    assert response.status_code == 200, response.text
    moved = links_by_id(client, user_report_id)
    assert set(moved) == {kept["id"], *(item["id"] for item in moving.values())}
    still = moved[kept["id"]]
    assert (still["year"], still["household_id"]) == (2027, str(kept_household_id))
    for age, item in moving.items():
        after = moved[item["id"]]
        assert_moved(
            move_store, item, after, household_id=after["household_id"], year=2027
        )
        assert person_values(household_copy(move_store, after["household_id"])) == {
            "age": {"2027": age}
        }


@pytest.mark.parametrize(
    ("link_years", "remaining_year"),
    [
        pytest.param((2026, 2027), 2027, id="one already for the new year"),
        pytest.param((2026, 2028), 2026, id="both for years it lacks"),
    ],
)
def test_one_link_of_a_saved_household_remains_when_two_would_be_for_one_year(
    move_store: LinkStore, *, link_years: tuple[int, int], remaining_year: int
) -> None:
    """The one already for that year stays, else the one for the earliest year."""
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.window_id, budget_window_years=3)
    user_household_id = user_household(move_store, stored_household(move_store))
    client = client_for(move_store)
    items = {
        year: linked_item(
            client, user_report_id, user_household_id, year=year, copy_into_year=True
        )
        for year in link_years
    }
    move_store.creator.requests.clear()

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.later_economy_id),
        budget_window_years=None,
    )

    assert response.status_code == 200, response.text
    [remaining] = links_by_id(client, user_report_id).values()
    assert remaining["id"] == items[remaining_year]["id"]
    assert remaining["year"] == 2027
    assert person_values(household_copy(move_store, remaining["household_id"])) == {
        "age": {"2027": 40}
    }
    # The deleted link's household isn't calculated.
    assert len(move_store.creator.requests) == 1


def test_a_link_to_be_deleted_that_changed_meanwhile_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.window_id, budget_window_years=3)
    user_household_id = user_household(move_store, stored_household(move_store))
    client = client_for(move_store)
    items = {
        year: linked_item(
            client, user_report_id, user_household_id, year=year, copy_into_year=True
        )
        for year in (2026, 2027)
    }
    newer_run_id = move_store.creator.store_run(UUID(items[2026]["report_id"]))
    move_store.creator.before_answering.append(
        lambda: move_store.links.patch_user_report_household(
            principal=ALICE,
            country_id="us",
            user_report_id=user_report_id,
            link_id=UUID(items[2026]["id"]),
            link_input=UserReportHouseholdUpdateInput(current_run_id=newer_run_id),
        )
    )

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.later_economy_id),
        budget_window_years=None,
    )

    assert response.status_code == 409, response.text
    assert named_report(client, user_report_id) == str(reports.window_id)
    stored = links_by_id(client, user_report_id)
    assert set(stored) == {item["id"] for item in items.values()}
    assert stored[items[2027]["id"]] == items[2027]
    assert stored[items[2026]["id"]]["current_run_id"] == str(newer_run_id)


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        pytest.param(
            {"age": {"2025": 39}, "employment_income": {"2026": 1_000}},
            "more than one year",
            id="values for two years",
        ),
        pytest.param(
            {"employment_income": {"2026-01": 1_000}},
            "a period other than a year",
            id="a value for one month",
        ),
    ],
)
def test_a_household_that_cant_be_copied_refuses_the_report_with_422(
    move_store: LinkStore, *, values: dict[str, Any], reason: str
) -> None:
    """Nothing changes, for the other household on the report too."""
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store, {"age": {"2026": 41}})),
    )
    item = linked_item(
        client, user_report_id, user_household(move_store, stored_household(move_store))
    )
    uncopyable_id = stored_household(move_store, values)
    with move_store.sessions.begin() as session:
        calculated = session.get(Report, UUID(item["report_id"]))
        assert calculated is not None
        calculated.household_id = uncopyable_id
    links = links_by_id(client, user_report_id)
    move_store.creator.requests.clear()

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.later_economy_id)
    )

    assert response.status_code == 422, response.text
    assert reason in response.json()["message"]
    assert move_store.creator.requests == []
    assert named_report(client, user_report_id) == str(reports.economy_id)
    assert links_by_id(client, user_report_id) == links


def test_a_copy_the_households_service_refuses_leaves_the_report_as_it_was(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    item = linked_item(
        client, user_report_id, user_household(move_store, stored_household(move_store))
    )
    unsupported_id = household_stored_without_validation(
        move_store, {**us_household_document({"age": {"2026": 41}}), "benunits": []}
    )
    with move_store.sessions.begin() as session:
        calculated = session.get(Report, UUID(item["report_id"]))
        assert calculated is not None
        calculated.household_id = unsupported_id
    links = links_by_id(client, user_report_id)
    move_store.creator.requests.clear()

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.later_economy_id)
    )

    assert response.status_code == 422, response.text
    assert "copy into 2027 can't be stored" in response.json()["message"]
    assert move_store.creator.requests == []
    assert named_report(client, user_report_id) == str(reports.economy_id)
    assert links_by_id(client, user_report_id) == links


def test_two_saved_households_of_one_stored_household_both_move_to_its_copy(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    items = [
        linked_item(client, user_report_id, user_household(move_store, household_id))
        for _saved_household in range(2)
    ]

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.later_economy_id)
    )

    assert response.status_code == 200, response.text
    moved = links_by_id(client, user_report_id)
    assert set(moved) == {item["id"] for item in items}
    [copy_id] = {after["household_id"] for after in moved.values()}
    for item in items:
        assert_moved(
            move_store, item, moved[item["id"]], household_id=copy_id, year=2027
        )


def test_an_update_refused_after_its_links_moved_leaves_every_link_as_it_was(
    move_store: LinkStore,
) -> None:
    """The report it names is deleted while the household reports are created.

    By then one link is deleted and the other moved, in the same transaction
    as the check that finds no such report.
    """
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.window_id, budget_window_years=3)
    user_household_id = user_household(move_store, stored_household(move_store))
    client = client_for(move_store)
    for year in (2026, 2027):
        linked_item(
            client, user_report_id, user_household_id, year=year, copy_into_year=True
        )
    links = links_by_id(client, user_report_id)

    def delete_new_report() -> None:
        with move_store.sessions.begin() as session:
            new_report = session.get(Report, reports.later_economy_id)
            assert new_report is not None
            session.delete(new_report)

    move_store.creator.before_answering.append(delete_new_report)

    response = patch_user_report(
        client,
        user_report_id,
        report_id=str(reports.later_economy_id),
        budget_window_years=None,
    )

    assert response.status_code == 404, response.text
    assert named_report(client, user_report_id) == str(reports.window_id)
    assert links_by_id(client, user_report_id) == links


def test_a_report_that_isnt_society_wide_is_refused_with_409(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household(move_store, household_id))
    other_household_report = move_store.creator.create_report(
        household_report(
            household_id,
            sides={"baseline": HouseholdPolicyChoice(), "reform": None},
            variables=None,
        )
    )
    links = links_by_id(client, user_report_id)
    move_store.creator.requests.clear()

    refused = patch_user_report(
        client, user_report_id, report_id=str(other_household_report.id)
    )
    # report_id can't be cleared, so naming only an API v1 report leaves both
    # references, which is refused as before any link moves.
    api_v1_only = patch_user_report(client, user_report_id, legacy_report_id=615)

    assert refused.status_code == 409, refused.text
    assert api_v1_only.status_code == 400, api_v1_only.text
    assert move_store.creator.requests == []
    assert named_report(client, user_report_id) == str(reports.economy_id)
    assert links_by_id(client, user_report_id) == links


def test_a_link_deleted_while_household_reports_were_created_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    item = linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    move_store.creator.before_answering.append(
        lambda: move_store.links.delete_user_report_household(
            principal=ALICE,
            country_id="us",
            user_report_id=user_report_id,
            link_id=UUID(item["id"]),
        )
    )

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.baseline_only_id)
    )

    assert response.status_code == 409, response.text
    assert named_report(client, user_report_id) == str(reports.economy_id)
    assert links_by_id(client, user_report_id) == {}


def test_a_link_given_another_run_while_household_reports_were_created_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    item = linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    newer_run_id = move_store.creator.store_run(UUID(item["report_id"]))
    move_store.creator.before_answering.append(
        lambda: move_store.links.patch_user_report_household(
            principal=ALICE,
            country_id="us",
            user_report_id=user_report_id,
            link_id=UUID(item["id"]),
            link_input=UserReportHouseholdUpdateInput(current_run_id=newer_run_id),
        )
    )

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.baseline_only_id)
    )

    assert response.status_code == 409, response.text
    assert named_report(client, user_report_id) == str(reports.economy_id)
    [stored] = links_by_id(client, user_report_id).values()
    assert (stored["report_id"], stored["current_run_id"]) == (
        item["report_id"],
        str(newer_run_id),
    )


def test_a_user_report_association_repointed_meanwhile_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    move_store.creator.before_answering.append(
        lambda: move_store.user_reports.patch_user_report(
            principal=ALICE,
            country_id="us",
            association_id=user_report_id,
            association_input=UserReportUpdateInput(
                report_id=reports.window_id, budget_window_years=3
            ),
        )
    )

    response = patch_user_report(
        client, user_report_id, report_id=str(reports.baseline_only_id)
    )

    assert response.status_code == 409, response.text
    assert named_report(client, user_report_id) == str(reports.window_id)


def test_a_failed_household_report_leaves_the_user_report_association_and_links(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    links = links_by_id(client, user_report_id)
    failing = client_for(
        move_store,
        user_reports=V2UserReportService(
            UserReportDatabaseSession(move_store.sessions),
            default_legacy_references(),
            reports=UnavailableReports(),
        ),
    )

    response = patch_user_report(
        failing, user_report_id, report_id=str(reports.baseline_only_id)
    )

    assert response.status_code == 503, response.text
    assert named_report(client, user_report_id) == str(reports.economy_id)
    assert links_by_id(client, user_report_id) == links


def test_a_patch_naming_no_other_report_leaves_the_links_as_they_are(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    links = links_by_id(client, user_report_id)
    move_store.creator.requests.clear()

    renamed = patch_user_report(client, user_report_id, name="Renamed")
    same_report = patch_user_report(
        client, user_report_id, report_id=str(reports.economy_id)
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["result"]["item"]["name"] == "Renamed"
    assert same_report.status_code == 200, same_report.text
    assert move_store.creator.requests == []
    assert links_by_id(client, user_report_id) == links


def test_naming_another_report_keeps_showing_the_households(
    move_store: LinkStore,
) -> None:
    """The link lists the households under the report the update names."""
    reports = move_store.reports
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(
        client,
        user_report_id,
        user_household(move_store, stored_household(move_store)),
    )
    shown = patch_user_report(client, user_report_id, show_households=True)
    assert shown.status_code == 200, shown.text

    moved = patch_user_report(
        client, user_report_id, report_id=str(reports.later_economy_id)
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["result"]["item"]["show_households"] is True
    [link] = links_by_id(client, user_report_id).values()
    assert link["year"] == 2027
    assert shared_households(move_store, user_report_id) == [
        shared_household(link, name=None)
    ]


def test_a_user_report_association_without_links_names_any_report_as_before(
    move_store: LinkStore,
) -> None:
    """Without links, no report service is needed and the new report isn't checked."""
    household_id = stored_household(move_store)
    household_report_id = move_store.creator.create_report(
        household_report(
            household_id,
            sides={"baseline": HouseholdPolicyChoice(), "reform": None},
            variables=None,
        )
    ).id
    move_store.creator.requests.clear()
    user_report_id = user_report(move_store, move_store.reports.economy_id)
    client = client_for(
        move_store,
        user_reports=V2UserReportService(
            UserReportDatabaseSession(move_store.sessions),
            default_legacy_references(),
        ),
    )

    response = patch_user_report(
        client, user_report_id, report_id=str(household_report_id)
    )

    assert response.status_code == 200, response.text
    assert named_report(client, user_report_id) == str(household_report_id)
    assert move_store.creator.requests == []


# PATCH /v2/user-households/{id} naming another household.


def test_naming_another_household_moves_each_link_to_a_household_report_of_it(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    user_household_id = user_household(move_store, stored_household(move_store))
    economy_user_report_id = user_report(move_store, reports.economy_id)
    baseline_only_user_report_id = user_report(move_store, reports.baseline_only_id)
    client = client_for(move_store)
    economy_link = linked_item(
        client,
        economy_user_report_id,
        user_household_id,
        variables=["household_net_income"],
    )
    baseline_only_link = linked_item(
        client, baseline_only_user_report_id, user_household_id
    )
    other_household_id = stored_household(move_store, {"age": {"2026": 41}})
    move_store.creator.requests.clear()

    response = patch_user_household(
        client, user_household_id, household_id=str(other_household_id)
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["household_id"] == str(other_household_id)
    requested = sorted(
        (report_input for report_input, _requester in move_store.creator.requests),
        key=lambda report_input: report_input.reform is None,
    )
    assert all(requester == ALICE for _input, requester in move_store.creator.requests)
    assert requested == [
        household_report(
            other_household_id,
            sides=economy_sides(move_store),
            variables=["household_net_income"],
        ),
        household_report(
            other_household_id,
            sides={
                "baseline": economy_sides(move_store)["baseline"],
                "reform": None,
            },
            variables=None,
        ),
    ]
    assert_moved(
        move_store,
        economy_link,
        links_by_id(client, economy_user_report_id)[economy_link["id"]],
        household_id=other_household_id,
    )
    assert_moved(
        move_store,
        baseline_only_link,
        links_by_id(client, baseline_only_user_report_id)[baseline_only_link["id"]],
        household_id=other_household_id,
    )


def test_a_link_of_another_year_moves_to_a_copy_of_the_new_household(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    later_user_report_id = user_report(move_store, reports.later_economy_id)
    economy_user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    later_link = linked_item(
        client, later_user_report_id, user_household_id, copy_into_year=True
    )
    same_year_link = linked_item(client, economy_user_report_id, user_household_id)
    other_household_id = stored_household(move_store, {"age": {"2026": 41}})

    response = patch_user_household(
        client, user_household_id, household_id=str(other_household_id)
    )

    assert response.status_code == 200, response.text
    assert named_household(client, user_household_id) == str(other_household_id)
    moved_later = links_by_id(client, later_user_report_id)[later_link["id"]]
    copy_id = UUID(moved_later["household_id"])
    assert copy_id not in {other_household_id, UUID(later_link["household_id"])}
    assert_moved(move_store, later_link, moved_later, household_id=copy_id)
    with move_store.sessions() as session:
        copied = session.get(Household, copy_id)
        assert copied is not None
        assert copied.default_year == 2027
        assert copied.household_data["people"][0]["values"] == {"age": {"2027": 41}}
    assert_moved(
        move_store,
        same_year_link,
        links_by_id(client, economy_user_report_id)[same_year_link["id"]],
        household_id=other_household_id,
    )


def test_a_household_that_cant_be_copied_into_a_links_year_refuses_the_patch_with_422(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, reports.later_economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id, copy_into_year=True)
    links = links_by_id(client, user_report_id)
    two_years_id = stored_household(
        move_store, {"age": {"2025": 39}, "employment_income": {"2026": 1_000}}
    )
    move_store.creator.requests.clear()

    response = patch_user_household(
        client, user_household_id, household_id=str(two_years_id)
    )

    assert response.status_code == 422, response.text
    assert "more than one year" in response.json()["message"]
    assert move_store.creator.requests == []
    assert named_household(client, user_household_id) == str(household_id)
    assert links_by_id(client, user_report_id) == links


def test_a_copy_the_households_service_refuses_refuses_the_patch_with_422(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, reports.later_economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id, copy_into_year=True)
    links = links_by_id(client, user_report_id)
    unsupported_id = household_stored_without_validation(
        move_store,
        {**us_household_document({"age": {"2026": 41}}), "benunits": []},
    )
    move_store.creator.requests.clear()

    response = patch_user_household(
        client, user_household_id, household_id=str(unsupported_id)
    )

    assert response.status_code == 422, response.text
    assert "benunits" in response.json()["message"]
    assert move_store.creator.requests == []
    assert named_household(client, user_household_id) == str(household_id)
    assert links_by_id(client, user_report_id) == links


def test_a_links_user_report_association_repointed_meanwhile_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id)
    other_household_id = stored_household(move_store, {"age": {"2026": 41}})
    move_store.creator.before_answering.append(
        lambda: move_store.user_reports.patch_user_report(
            principal=ALICE,
            country_id="us",
            association_id=user_report_id,
            association_input=UserReportUpdateInput(report_id=reports.baseline_only_id),
        )
    )

    response = patch_user_household(
        client, user_household_id, household_id=str(other_household_id)
    )

    assert response.status_code == 409, response.text
    assert named_household(client, user_household_id) == str(household_id)
    [link] = links_by_id(client, user_report_id).values()
    assert link["household_id"] == str(household_id)


def test_a_user_household_association_repointed_meanwhile_refuses_the_move(
    move_store: LinkStore,
) -> None:
    reports = move_store.reports
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, reports.economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id)
    other_household_id = stored_household(move_store, {"age": {"2026": 41}})
    third_household_id = stored_household(move_store, {"age": {"2026": 42}})
    move_store.creator.before_answering.append(
        lambda: move_store.user_households.patch_user_household(
            principal=ALICE,
            country_id="us",
            association_id=user_household_id,
            association_input=UserHouseholdUpdateInput(household_id=third_household_id),
        )
    )

    response = patch_user_household(
        client, user_household_id, household_id=str(other_household_id)
    )

    assert response.status_code == 409, response.text
    assert named_household(client, user_household_id) == str(third_household_id)
    [link] = links_by_id(client, user_report_id).values()
    assert link["household_id"] == str(third_household_id)


def test_a_failed_household_report_leaves_the_user_household_association_and_links(
    move_store: LinkStore,
) -> None:
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, move_store.reports.economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id)
    links = links_by_id(client, user_report_id)
    failing = client_for(
        move_store,
        user_households=V2UserHouseholdService(
            UserHouseholdDatabaseSession(move_store.sessions),
            reports=UnavailableReports(),
            households=move_store.households,
        ),
    )

    response = patch_user_household(
        failing,
        user_household_id,
        household_id=str(stored_household(move_store, {"age": {"2026": 41}})),
    )

    assert response.status_code == 503, response.text
    assert named_household(client, user_household_id) == str(household_id)
    assert links_by_id(client, user_report_id) == links


def test_a_patch_naming_no_other_household_leaves_the_links_as_they_are(
    move_store: LinkStore,
) -> None:
    household_id = stored_household(move_store)
    user_household_id = user_household(move_store, household_id)
    user_report_id = user_report(move_store, move_store.reports.economy_id)
    client = client_for(move_store)
    linked_item(client, user_report_id, user_household_id)
    links = links_by_id(client, user_report_id)
    move_store.creator.requests.clear()

    renamed = patch_user_household(client, user_household_id, name="Renamed")
    same_household = patch_user_household(
        client, user_household_id, household_id=str(household_id)
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["result"]["item"]["name"] == "Renamed"
    assert same_household.status_code == 200, same_household.text
    assert move_store.creator.requests == []
    assert links_by_id(client, user_report_id) == links


def test_a_user_household_association_without_links_names_any_household_as_before(
    move_store: LinkStore,
) -> None:
    """Without links, neither the report service nor the households service is used."""
    user_household_id = user_household(move_store, stored_household(move_store))
    two_years_id = stored_household(
        move_store, {"age": {"2025": 39}, "employment_income": {"2026": 1_000}}
    )
    client = client_for(
        move_store,
        user_households=V2UserHouseholdService(
            UserHouseholdDatabaseSession(move_store.sessions)
        ),
    )

    repointed = patch_user_household(
        client, user_household_id, household_id=str(two_years_id)
    )

    assert repointed.status_code == 200, repointed.text
    assert repointed.json()["result"]["item"]["household_id"] == str(two_years_id)
    assert move_store.creator.requests == []

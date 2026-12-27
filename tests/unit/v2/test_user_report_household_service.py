"""Linking user-household associations to a society-wide user-report association.

The routes run the real service on SQLite's copy of the v2 schema. Linking
a household creates its household report through a stand-in for
``V2StoredReportService`` (``StoringHouseholdReportCreator``), and a copy
into the link's year is stored through the real households service, so
identical copies share one row.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlmodel import col, func, select

from policyengine_api.data.v2.models import (
    Dataset,
    Household,
    PublishedReport,
    Report,
    ReportRun,
    Simulation,
    SimulationRun,
    SimulationType,
    TaxBenefitModelVersion,
    User,
    UserReportUserHousehold,
)
from policyengine_api.data.v2.models.base import utc_now
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
from policyengine_api.services.v2.households.types import (
    NativeHouseholdCreationInput,
)
from policyengine_api.services.v2.identity.types import AccountConversionOutcome
from policyengine_api.services.v2.simulation_service.types import (
    HouseholdPolicyChoice,
    HouseholdReportCreationInput,
    SimulationServiceUnavailableError,
)
from policyengine_api.services.v2.user_accounts.database_session import (
    AccountDatabaseSession,
)
from policyengine_api.services.v2.user_accounts.services import V2AccountService
from policyengine_api.services.v2.user_households.database_session import (
    UserHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_households.services import (
    V2UserHouseholdService,
)
from policyengine_api.services.v2.user_households.types import (
    UserHouseholdCreateFields,
    UserHouseholdUpdateInput,
)
from policyengine_api.services.v2.user_report_households.database_connectors import (
    reads as link_reads,
)
from policyengine_api.services.v2.user_report_households.database_session import (
    UserReportHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_report_households.services import (
    V2UserReportHouseholdService,
)
from policyengine_api.services.v2.user_report_households.types import (
    UserReportHouseholdCreateFields,
)
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import (
    UserReportCreateFields,
    UserReportUpdateInput,
)
from tests.unit.v2.sqlite_report_rows import report_service
from tests.unit.v2.user_report_household_support import (
    StoringHouseholdReportCreator,
    us_household_document,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    BOB,
    SIGNED_OUT_BROWSER,
    default_legacy_references,
    store_v1_household_number,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from httpx import Response
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from policyengine_api.services.v2.stored_reports.types import StoredReportRead
    from policyengine_api.services.v2.user_accounts.types import AccountUpgrade
    from tests.unit.v2.user_service_support import V2Store

COUNTRY = "?country_id=us"


@dataclass(frozen=True)
class SocietyWideReports:
    """The society-wide reports a test links households to.

    ``economy_id`` (2026) compares current law under one dynamic with the
    policy under another, and ``economy_run_id`` is a run of it.
    ``later_economy_id`` is the same comparison in 2027, ``baseline_only_id``
    a 2026 economy report with no reform simulation, and ``window_id`` a
    budget window of 2026 to 2028.
    """

    economy_id: UUID
    economy_run_id: UUID
    later_economy_id: UUID
    baseline_only_id: UUID
    window_id: UUID


@dataclass(frozen=True)
class LinkStore:
    """The SQLite store, its reports, and the services the tests call."""

    store: V2Store
    reports: SocietyWideReports
    creator: StoringHouseholdReportCreator
    links: V2UserReportHouseholdService
    user_reports: V2UserReportService
    user_households: V2UserHouseholdService
    households: V2HouseholdService

    @property
    def sessions(self) -> sessionmaker[Session]:
        return self.store.sessions


@dataclass(frozen=True)
class SideToStore:
    policy_id: UUID | None
    dynamic_id: UUID | None


def store_society_wide_report(  # noqa: PLR0913  # the session and place, then each column a test varies
    session: Session,
    version: TaxBenefitModelVersion,
    dataset_id: UUID,
    *,
    year: int,
    baseline: SideToStore,
    reform: SideToStore | None,
    budget_window_size: int | None = None,
) -> tuple[UUID, list[UUID]]:
    """Store an economy report or budget window; return it and its simulations."""
    simulations = [
        Simulation(
            simulation_type=SimulationType.ECONOMY,
            dataset_id=dataset_id,
            policy_id=side.policy_id,
            dynamic_id=side.dynamic_id,
            tax_benefit_model_version_id=version.id,
            year=year,
        )
        for side in (baseline, reform)
        if side is not None
    ]
    session.add_all(simulations)
    session.flush()
    report = Report(
        country="us",
        type="economy" if budget_window_size is None else "budget_window",
        tax_benefit_model_id=version.model_id,
        policy_id=None if reform is None else reform.policy_id,
        baseline_simulation_id=simulations[0].id,
        reform_simulation_id=None if reform is None else simulations[1].id,
        dataset_id=dataset_id,
        year=year,
        budget_window_size=budget_window_size,
        inputs={},
    )
    session.add(report)
    session.flush()
    return report.id, [simulation.id for simulation in simulations]


def store_economy_run(
    session: Session,
    version: TaxBenefitModelVersion,
    report_id: UUID,
    simulations: list[UUID],
) -> UUID:
    """Store a pending run of an economy report and of its two simulations."""
    simulation_runs = [
        SimulationRun(
            simulation_id=simulation_id,
            year=2026,
            tax_benefit_model_version_id=version.id,
            country_package_version="1.5.0",
            policyengine_version="4.2.0",
        )
        for simulation_id in simulations
    ]
    session.add_all(simulation_runs)
    session.flush()
    run = ReportRun(
        report_id=report_id,
        baseline_simulation_run_id=simulation_runs[0].id,
        reform_simulation_run_id=simulation_runs[1].id,
        country_package_version="1.5.0",
        policyengine_version="4.2.0",
    )
    session.add(run)
    session.flush()
    return run.id


def store_reports(store: V2Store) -> tuple[SocietyWideReports, UUID, UUID]:
    """Store the society-wide reports; return them, the model and its version."""
    with store.sessions.begin() as session:
        version = session.exec(select(TaxBenefitModelVersion)).one()
        dataset = Dataset(
            name="enhanced_cps_2024", year=2026, tax_benefit_model_version_id=version.id
        )
        session.add(dataset)
        session.flush()
        baseline = SideToStore(policy_id=None, dynamic_id=store.dynamic_id)
        reform = SideToStore(
            policy_id=store.policy_id, dynamic_id=store.other_dynamic_id
        )
        economy_id, economy_simulations = store_society_wide_report(
            session, version, dataset.id, year=2026, baseline=baseline, reform=reform
        )
        reports = SocietyWideReports(
            economy_id=economy_id,
            economy_run_id=store_economy_run(
                session, version, economy_id, economy_simulations
            ),
            later_economy_id=store_society_wide_report(
                session,
                version,
                dataset.id,
                year=2027,
                baseline=baseline,
                reform=reform,
            )[0],
            baseline_only_id=store_society_wide_report(
                session, version, dataset.id, year=2026, baseline=baseline, reform=None
            )[0],
            window_id=store_society_wide_report(
                session,
                version,
                dataset.id,
                year=2026,
                baseline=baseline,
                reform=reform,
                budget_window_size=3,
            )[0],
        )
        return reports, version.model_id, version.id


@pytest.fixture
def link_store() -> Iterator[LinkStore]:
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


def stored_household(
    link_store: LinkStore,
    person_values: dict[str, Any] | None = None,
    *,
    default_year: int = 2026,
) -> UUID:
    """Store a US household through the households service; return its ID."""
    return link_store.households.create_household(
        NativeHouseholdCreationInput(
            country_id="us",
            default_year=default_year,
            household_data=us_household_document(
                {"age": {str(default_year): 40}}
                if person_values is None
                else person_values
            ),
        )
    ).item.id


def user_household(
    link_store: LinkStore,
    household_id: UUID | None,
    *,
    principal: AccountPrincipal = ALICE,
) -> UUID:
    """Store the principal's user-household association; None names a v1 household."""
    association_id = link_store.user_households.create_user_household(
        principal=principal,
        association_input=UserHouseholdCreateFields(
            country_id="us",
            household_id=household_id or link_store.store.household_id,
        ),
    ).id
    if household_id is None:
        store_v1_household_number(
            link_store.sessions,
            association_id,
            legacy_household_id=10,
            household_id=None,
        )
    return association_id


def user_report(
    link_store: LinkStore,
    report_id: UUID | None,
    *,
    principal: AccountPrincipal = ALICE,
    budget_window_years: int | None = None,
) -> UUID:
    """Store the principal's user-report association; None names a v1 report."""
    fields = (
        UserReportCreateFields(country_id="us", legacy_report_id=615)
        if report_id is None
        else UserReportCreateFields(
            country_id="us",
            report_id=report_id,
            budget_window_years=budget_window_years,
        )
    )
    return link_store.user_reports.create_user_report(
        principal=principal, association_input=fields
    ).id


def client_for(
    link_store: LinkStore, principal: AccountPrincipal = ALICE
) -> TestClient:
    client, _flask_calls = user_route_client(
        require_user=lambda: principal,
        v2_user_report_household_service_factory=lambda: link_store.links,
        v2_user_report_service_factory=lambda: link_store.user_reports,
    )
    return client


def link(
    client: TestClient, user_report_id: UUID, user_household_id: UUID, **fields: Any
) -> Response:
    return client.post(
        f"/v2/user-reports/{user_report_id}/households{COUNTRY}",
        json={"user_household_id": str(user_household_id), **fields},
    )


def linked_item(
    client: TestClient, user_report_id: UUID, user_household_id: UUID, **fields: Any
) -> dict[str, Any]:
    response = link(client, user_report_id, user_household_id, **fields)
    assert response.status_code == 201, response.text
    return response.json()["result"]["item"]


def listed(client: TestClient, user_report_id: UUID) -> Response:
    return client.get(f"/v2/user-reports/{user_report_id}/households{COUNTRY}")


def link_rows(link_store: LinkStore) -> int:
    with link_store.sessions() as session:
        return session.exec(
            select(func.count()).select_from(UserReportUserHousehold)
        ).one()


def test_a_household_of_the_reports_year_is_linked_through_a_new_household_report(
    link_store: LinkStore,
) -> None:
    household_id = stored_household(link_store)
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.economy_id)

    response = link(
        client_for(link_store),
        user_report_id,
        user_household_id,
        variables=["household_net_income", "employment_income"],
    )

    assert response.status_code == 201, response.text
    item = response.json()["result"]["item"]
    [(report_input, requester)] = link_store.creator.requests
    assert report_input == HouseholdReportCreationInput(
        kind="household",
        country_id="us",
        household_id=household_id,
        baseline=HouseholdPolicyChoice(
            policy_id=None, dynamic_id=link_store.store.dynamic_id
        ),
        reform=HouseholdPolicyChoice(
            policy_id=link_store.store.policy_id,
            dynamic_id=link_store.store.other_dynamic_id,
        ),
        variables=["household_net_income", "employment_income"],
    )
    assert requester == ALICE
    [report_id] = link_store.creator.report_ids
    with link_store.sessions() as session:
        [run_id] = session.exec(
            select(col(ReportRun.id)).where(col(ReportRun.report_id) == report_id)
        ).all()
    assert item["user_report_id"] == str(user_report_id)
    assert item["user_household_id"] == str(user_household_id)
    assert item["year"] == 2026
    assert item["report_id"] == str(report_id)
    assert item["household_id"] == str(household_id)
    assert item["current_run_id"] == str(run_id)
    assert set(item) == {
        "id",
        "user_report_id",
        "user_household_id",
        "year",
        "report_id",
        "household_id",
        "current_run_id",
        "created_at",
        "updated_at",
    }


def test_a_link_already_stored_is_answered_with_200_and_nothing_changes(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    first = linked_item(client, user_report_id, user_household_id)

    again = link(
        client, user_report_id, user_household_id, year=2026, variables=["a_variable"]
    )

    assert again.status_code == 200, again.text
    assert again.json()["result"]["item"] == first
    assert len(link_store.creator.requests) == 1
    assert link_rows(link_store) == 1


def test_a_report_without_a_reform_creates_a_household_report_of_the_baseline_alone(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.baseline_only_id)

    linked_item(client_for(link_store), user_report_id, user_household_id)

    [(report_input, _requester)] = link_store.creator.requests
    assert report_input.reform is None
    assert report_input.variables is None


def test_the_links_are_listed_in_the_order_they_were_added(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    first = linked_item(
        client, user_report_id, user_household(link_store, stored_household(link_store))
    )
    second = linked_item(
        client,
        user_report_id,
        user_household(link_store, stored_household(link_store, {"age": {"2026": 41}})),
    )

    response = listed(client, user_report_id)

    assert response.status_code == 200, response.text
    assert response.json()["result"]["items"] == [first, second]


def test_another_users_user_report_association_is_not_found(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    bobs_user_household_id = user_household(
        link_store, stored_household(link_store), principal=BOB
    )
    bob = client_for(link_store, BOB)

    responses = [
        link(bob, user_report_id, bobs_user_household_id),
        listed(bob, user_report_id),
        listed(client_for(link_store, SIGNED_OUT_BROWSER), user_report_id),
        listed(client_for(link_store), uuid4()),
    ]

    assert [response.status_code for response in responses] == [404] * 4
    assert link_store.creator.requests == []


def test_another_users_user_household_association_is_refused_with_422(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    bobs_user_household_id = user_household(
        link_store, stored_household(link_store), principal=BOB
    )
    client = client_for(link_store)

    responses = [
        link(client, user_report_id, bobs_user_household_id),
        link(client, user_report_id, uuid4()),
    ]

    assert [response.status_code for response in responses] == [422] * 2
    assert link_store.creator.requests == []


def test_a_user_report_association_naming_no_society_wide_report_is_refused(
    link_store: LinkStore,
) -> None:
    household_id = stored_household(link_store)
    user_household_id = user_household(link_store, household_id)
    household_report = link_store.creator.create_report(
        HouseholdReportCreationInput(
            kind="household",
            country_id="us",
            household_id=household_id,
            baseline=HouseholdPolicyChoice(),
        )
    )
    link_store.creator.requests.clear()
    client = client_for(link_store)

    responses = [
        link(client, user_report(link_store, household_report.id), user_household_id),
        link(client, user_report(link_store, None), user_household_id),
    ]

    assert [response.status_code for response in responses] == [409] * 2
    assert link_store.creator.requests == []


def test_a_user_household_association_naming_only_an_api_v1_household_is_refused(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)

    response = link(
        client_for(link_store), user_report_id, user_household(link_store, None)
    )

    assert response.status_code == 409, response.text
    assert link_store.creator.requests == []


def test_a_year_other_than_the_economy_reports_is_refused(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)

    refused = link(
        client, user_report_id, user_household_id, year=2027, copy_into_year=True
    )
    named = link(client, user_report_id, user_household_id, year=2026)

    assert refused.status_code == 409, refused.text
    assert named.status_code == 201, named.text
    assert named.json()["result"]["item"]["year"] == 2026


def test_a_budget_window_links_a_household_for_one_of_its_years(
    link_store: LinkStore,
) -> None:
    household_id = stored_household(link_store)
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(
        link_store, link_store.reports.window_id, budget_window_years=3
    )
    client = client_for(link_store)

    refused = [
        link(client, user_report_id, user_household_id),
        link(client, user_report_id, user_household_id, year=2029, copy_into_year=True),
        link(client, user_report_id, user_household_id, year=2025, copy_into_year=True),
    ]
    first_year = linked_item(client, user_report_id, user_household_id, year=2026)
    last_year = linked_item(
        client, user_report_id, user_household_id, year=2028, copy_into_year=True
    )

    assert [response.status_code for response in refused] == [409] * 3
    assert (first_year["year"], first_year["household_id"]) == (2026, str(household_id))
    assert last_year["year"] == 2028
    assert last_year["household_id"] != str(household_id)
    assert [
        item["id"] for item in listed(client, user_report_id).json()["result"]["items"]
    ] == [
        first_year["id"],
        last_year["id"],
    ]


def test_a_household_from_another_year_is_linked_only_with_copy_into_year(
    link_store: LinkStore,
) -> None:
    household_id = stored_household(link_store)
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)
    client = client_for(link_store)

    refused = link(client, user_report_id, user_household_id)

    assert refused.status_code == 409, refused.text
    message = refused.json()["message"]
    assert "2026" in message
    assert "2027" in message
    assert "copy_into_year" in message
    assert link_store.creator.requests == []
    assert link_rows(link_store) == 0

    item = linked_item(client, user_report_id, user_household_id, copy_into_year=True)

    copy_id = UUID(item["household_id"])
    assert copy_id != household_id
    assert item["year"] == 2027
    [(report_input, _requester)] = link_store.creator.requests
    assert report_input.household_id == copy_id
    with link_store.sessions() as session:
        copied = session.get(Household, copy_id)
        assert copied is not None
        assert copied.default_year == 2027
        assert copied.household_data["people"][0]["values"] == {"age": {"2027": 40}}
    association = link_store.user_households.get_user_household(
        principal=ALICE, country_id="us", association_id=user_household_id
    )
    assert association.household_id == household_id


def test_identical_copies_share_one_stored_household(link_store: LinkStore) -> None:
    household_id = stored_household(link_store)
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)
    client = client_for(link_store)
    with link_store.sessions() as session:
        households_before = session.exec(
            select(func.count()).select_from(Household)
        ).one()

    first = linked_item(
        client,
        user_report_id,
        user_household(link_store, household_id),
        copy_into_year=True,
    )
    second = linked_item(
        client,
        user_report_id,
        user_household(link_store, household_id),
        copy_into_year=True,
    )

    assert first["household_id"] == second["household_id"]
    assert first["id"] != second["id"]
    with link_store.sessions() as session:
        households_after = session.exec(
            select(func.count()).select_from(Household)
        ).one()
    assert households_after == households_before + 1


def test_a_refused_copy_answers_422_with_the_reason(link_store: LinkStore) -> None:
    household_id = stored_household(
        link_store, {"age": {"2025": 39}, "employment_income": {"2026": 1_000}}
    )
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)

    response = link(
        client_for(link_store), user_report_id, user_household_id, copy_into_year=True
    )

    assert response.status_code == 422, response.text
    assert "more than one year" in response.json()["message"]
    assert link_store.creator.requests == []
    assert link_rows(link_store) == 0


@pytest.mark.parametrize(
    ("person_values", "reason"),
    [
        (
            {"age": {"2025": 39}, "employment_income": {"2026": 1_000}},
            "more than one year",
        ),
        (
            {"age": {"2026": 40}, "employment_income": {"2026-01": 100}},
            "a period other than a year or ETERNITY",
        ),
    ],
    ids=["inputs_for_two_years", "a_value_by_month"],
)
def test_a_household_that_cant_be_copied_answers_422_without_copy_into_year(
    link_store: LinkStore, person_values: dict[str, Any], reason: str
) -> None:
    user_household_id = user_household(
        link_store, stored_household(link_store, person_values)
    )
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)

    response = link(client_for(link_store), user_report_id, user_household_id)

    assert response.status_code == 422, response.text
    assert reason in response.json()["message"]
    assert link_store.creator.requests == []
    assert link_rows(link_store) == 0


def household_stored_without_validation(
    link_store: LinkStore, household_data: dict[str, Any], *, default_year: int = 2026
) -> UUID:
    """Store a household the households service would refuse, as an old row may be."""
    with link_store.sessions.begin() as session:
        household = Household(
            country_id="us",
            default_year=default_year,
            household_data=household_data,
            canonicalization_version=1,
            content_hash=uuid4().hex * 2,
        )
        session.add(household)
        session.flush()
        return household.id


def test_a_copy_the_households_service_refuses_answers_422_with_the_reason(
    link_store: LinkStore,
) -> None:
    household_id = household_stored_without_validation(
        link_store, {**us_household_document({"age": {"2026": 40}}), "benunits": []}
    )
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)

    response = link(
        client_for(link_store), user_report_id, user_household_id, copy_into_year=True
    )

    assert response.status_code == 422, response.text
    assert "benunits" in response.json()["message"]
    assert link_store.creator.requests == []
    assert link_rows(link_store) == 0


def test_a_copy_whose_creation_input_is_invalid_answers_422_with_the_reason(
    link_store: LinkStore,
) -> None:
    too_deep: dict[str, Any] = {}
    innermost = too_deep
    for _level in range(105):
        innermost["inner"] = {}
        innermost = innermost["inner"]
    household_id = household_stored_without_validation(
        link_store, {**us_household_document({"age": {"2026": 40}}), "spm": too_deep}
    )
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.later_economy_id)

    response = link(
        client_for(link_store), user_report_id, user_household_id, copy_into_year=True
    )

    assert response.status_code == 422, response.text
    assert "nested containers" in response.json()["message"]
    assert link_store.creator.requests == []
    assert link_rows(link_store) == 0


def test_a_user_household_association_changed_meanwhile_is_refused(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    other_household_id = stored_household(link_store, {"age": {"2026": 41}})
    link_store.creator.before_answering.append(
        lambda: link_store.user_households.patch_user_household(
            principal=ALICE,
            country_id="us",
            association_id=user_household_id,
            association_input=UserHouseholdUpdateInput(household_id=other_household_id),
        )
    )
    client = client_for(link_store)

    response = link(client, user_report_id, user_household_id)

    assert response.status_code == 409, response.text
    assert listed(client, user_report_id).json()["result"]["items"] == []


def test_a_user_report_association_changed_meanwhile_is_refused(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    link_store.creator.before_answering.append(
        lambda: link_store.user_reports.patch_user_report(
            principal=ALICE,
            country_id="us",
            association_id=user_report_id,
            association_input=UserReportUpdateInput(
                report_id=link_store.reports.baseline_only_id
            ),
        )
    )
    client = client_for(link_store)

    response = link(client, user_report_id, user_household_id)

    assert response.status_code == 409, response.text
    assert link_rows(link_store) == 0


def test_a_user_household_association_deleted_meanwhile_is_refused_with_422(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    link_store.creator.before_answering.append(
        lambda: link_store.user_households.delete_user_household(
            principal=ALICE, country_id="us", association_id=user_household_id
        )
    )

    response = link(client_for(link_store), user_report_id, user_household_id)

    assert response.status_code == 422, response.text
    assert str(user_household_id) in response.json()["message"]
    assert link_rows(link_store) == 0


def test_a_browser_that_signs_in_while_its_household_report_is_created_gets_401(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(
        link_store, stored_household(link_store), principal=SIGNED_OUT_BROWSER
    )
    user_report_id = user_report(
        link_store, link_store.reports.economy_id, principal=SIGNED_OUT_BROWSER
    )
    accounts = V2AccountService(AccountDatabaseSession(link_store.sessions))
    link_store.creator.before_answering.append(
        lambda: accounts.upgrade_account(
            principal=ALICE,
            unauthenticated_user_id=SIGNED_OUT_BROWSER.user_id,
            country_id="us",
        )
    )

    response = link(
        client_for(link_store, SIGNED_OUT_BROWSER), user_report_id, user_household_id
    )

    assert response.status_code == 401, response.text
    [(_report_input, requester)] = link_store.creator.requests
    assert requester == SIGNED_OUT_BROWSER
    assert link_rows(link_store) == 0


def test_an_account_deleted_while_its_household_report_is_created_gets_404(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    accounts = V2AccountService(AccountDatabaseSession(link_store.sessions))
    link_store.creator.before_answering.append(
        lambda: accounts.delete_account(principal=ALICE)
    )

    response = link(client_for(link_store), user_report_id, user_household_id)

    assert response.status_code == 404, response.text
    assert str(user_report_id) in response.json()["message"]
    assert link_rows(link_store) == 0


def browser_user_exists(link_store: LinkStore) -> bool:
    """Return whether the signed-out browser's user is stored."""
    with link_store.sessions() as session:
        return session.get(User, SIGNED_OUT_BROWSER.user_id) is not None


def test_a_browser_merged_into_an_existing_account_meanwhile_gets_404(
    link_store: LinkStore,
) -> None:
    accounts = V2AccountService(AccountDatabaseSession(link_store.sessions))
    accounts.get_account(principal=ALICE, country_id="us")
    user_household_id = user_household(
        link_store, stored_household(link_store), principal=SIGNED_OUT_BROWSER
    )
    user_report_id = user_report(
        link_store, link_store.reports.economy_id, principal=SIGNED_OUT_BROWSER
    )
    upgrades: list[AccountUpgrade] = []
    link_store.creator.before_answering.append(
        lambda: upgrades.append(
            accounts.upgrade_account(
                principal=ALICE,
                unauthenticated_user_id=SIGNED_OUT_BROWSER.user_id,
                country_id="us",
            )
        )
    )

    response = link(
        client_for(link_store, SIGNED_OUT_BROWSER), user_report_id, user_household_id
    )

    [upgrade] = upgrades
    assert upgrade.outcome is AccountConversionOutcome.MERGED
    assert response.status_code == 404, response.text
    assert str(user_report_id) in response.json()["message"]
    assert link_rows(link_store) == 0
    assert not browser_user_exists(link_store)


def test_a_browser_that_deletes_its_account_meanwhile_gets_404(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(
        link_store, stored_household(link_store), principal=SIGNED_OUT_BROWSER
    )
    user_report_id = user_report(
        link_store, link_store.reports.economy_id, principal=SIGNED_OUT_BROWSER
    )
    accounts = V2AccountService(AccountDatabaseSession(link_store.sessions))
    link_store.creator.before_answering.append(
        lambda: accounts.delete_account(principal=SIGNED_OUT_BROWSER)
    )

    response = link(
        client_for(link_store, SIGNED_OUT_BROWSER), user_report_id, user_household_id
    )

    assert response.status_code == 404, response.text
    assert str(user_report_id) in response.json()["message"]
    assert link_rows(link_store) == 0
    assert not browser_user_exists(link_store)


def test_an_identical_link_stored_meanwhile_is_answered_with_200(
    link_store: LinkStore,
) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    concurrent: list[Any] = []
    link_store.creator.before_answering.append(
        lambda: concurrent.append(
            link_store.links.create_user_report_household(
                principal=ALICE,
                country_id="us",
                user_report_id=user_report_id,
                link_input=UserReportHouseholdCreateFields(
                    user_household_id=user_household_id
                ),
            )
        )
    )

    response = link(client_for(link_store), user_report_id, user_household_id)

    assert response.status_code == 200, response.text
    [stored] = concurrent
    assert stored.created is True
    assert response.json()["result"]["item"]["id"] == str(stored.item.id)
    assert link_rows(link_store) == 1


class UnavailableReports:
    """A report service whose simulation service cannot be asked."""

    def create_report(
        self,
        report_input: HouseholdReportCreationInput,
        *,
        requester: AccountPrincipal | None = None,
    ) -> StoredReportRead:
        message = "The simulation service is unavailable"
        raise SimulationServiceUnavailableError(message)


def test_a_failed_report_creation_stores_no_link(link_store: LinkStore) -> None:
    user_household_id = user_household(link_store, stored_household(link_store))
    user_report_id = user_report(link_store, link_store.reports.economy_id)

    links = V2UserReportHouseholdService(
        UserReportHouseholdDatabaseSession(link_store.sessions),
        reports=UnavailableReports(),
        households=link_store.households,
    )
    client, _flask_calls = user_route_client(
        require_user=lambda: ALICE,
        v2_user_report_household_service_factory=lambda: links,
    )

    response = link(client, user_report_id, user_household_id)

    assert response.status_code == 503, response.text
    assert link_rows(link_store) == 0


def test_the_variables_a_links_run_calculates_are_read_from_its_baseline_run(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    listed_variables = linked_item(
        client,
        user_report_id,
        user_household(link_store, stored_household(link_store)),
        variables=["household_net_income", "employment_income"],
    )
    every_variable = linked_item(
        client,
        user_report_id,
        user_household(link_store, stored_household(link_store, {"age": {"2026": 41}})),
    )

    with link_store.sessions() as session:
        assert link_reads.read_household_report_run_variables(
            session, report_run_id=UUID(listed_variables["current_run_id"])
        ) == ["employment_income", "household_net_income"]
        assert (
            link_reads.read_household_report_run_variables(
                session, report_run_id=UUID(every_variable["current_run_id"])
            )
            is None
        )


def test_a_patch_sets_another_run_of_the_links_household_report(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    item = linked_item(
        client, user_report_id, user_household(link_store, stored_household(link_store))
    )
    newer_run_id = link_store.creator.store_run(UUID(item["report_id"]))
    path = f"/v2/user-reports/{user_report_id}/households/{item['id']}{COUNTRY}"

    changed = client.patch(path, json={"current_run_id": str(newer_run_id)})
    another_reports_run = client.patch(
        path, json={"current_run_id": str(link_store.reports.economy_run_id)}
    )
    no_run = client.patch(path, json={"current_run_id": str(uuid4())})

    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["item"]["current_run_id"] == str(newer_run_id)
    assert changed.json()["result"]["item"]["report_id"] == item["report_id"]
    assert another_reports_run.status_code == 409, another_reports_run.text
    assert no_run.status_code == 409, no_run.text
    [stored] = listed(client, user_report_id).json()["result"]["items"]
    assert stored["current_run_id"] == str(newer_run_id)


def test_a_link_outside_the_principals_user_report_association_is_not_found(
    link_store: LinkStore,
) -> None:
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    other_user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    item = linked_item(
        client, user_report_id, user_household(link_store, stored_household(link_store))
    )
    body = {"current_run_id": item["current_run_id"]}
    paths = [
        f"/v2/user-reports/{user_report_id}/households/{uuid4()}{COUNTRY}",
        f"/v2/user-reports/{other_user_report_id}/households/{item['id']}{COUNTRY}",
    ]
    bob = client_for(link_store, BOB)
    own_path = f"/v2/user-reports/{user_report_id}/households/{item['id']}{COUNTRY}"

    responses = [
        *(client.patch(path, json=body) for path in paths),
        *(client.delete(path) for path in paths),
        bob.patch(own_path, json=body),
        bob.delete(own_path),
    ]

    assert [response.status_code for response in responses] == [404] * 6
    assert link_rows(link_store) == 1


def test_a_delete_removes_only_the_link(link_store: LinkStore) -> None:
    household_id = stored_household(link_store)
    user_household_id = user_household(link_store, household_id)
    user_report_id = user_report(link_store, link_store.reports.economy_id)
    client = client_for(link_store)
    item = linked_item(client, user_report_id, user_household_id)

    response = client.delete(
        f"/v2/user-reports/{user_report_id}/households/{item['id']}{COUNTRY}"
    )

    assert response.status_code == 204, response.text
    assert listed(client, user_report_id).json()["result"]["items"] == []
    association = link_store.user_households.get_user_household(
        principal=ALICE, country_id="us", association_id=user_household_id
    )
    assert association.household_id == household_id
    with link_store.sessions() as session:
        assert session.get(Report, UUID(item["report_id"])) is not None
        assert session.get(ReportRun, UUID(item["current_run_id"])) is not None
        assert session.get(Household, household_id) is not None


def shared_households(
    link_store: LinkStore, user_report_id: UUID
) -> list[dict[str, Any]]:
    """Read the user-report association by its link, with no credential."""
    client, _flask_calls = user_route_client(
        require_user=None,
        v2_user_report_service_factory=lambda: link_store.user_reports,
    )
    response = client.get(f"/v2/shared-reports/{user_report_id}{COUNTRY}")
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]["households"]


def set_households_shown(
    client: TestClient, user_report_id: UUID, *, shown: bool
) -> None:
    """Set whether the user-report association's link lists its households."""
    response = client.patch(
        f"/v2/user-reports/{user_report_id}{COUNTRY}", json={"show_households": shown}
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["show_households"] is shown


def shared_household(item: dict[str, Any], *, name: str | None) -> dict[str, Any]:
    """Return the owner's link ``item`` as the shared read lists it."""
    return {
        "id": item["id"],
        "name": name,
        "year": item["year"],
        "report_id": item["report_id"],
        "household_id": item["household_id"],
        "current_run_id": item["current_run_id"],
    }


def test_the_shared_read_lists_the_households_only_while_their_owner_shows_them(
    link_store: LinkStore,
) -> None:
    """In the order they were added, published or not, with one added later."""
    report_id = link_store.reports.economy_id
    user_report_id = user_report(link_store, report_id)
    other_user_report_id = user_report(link_store, report_id)
    client = client_for(link_store)
    named_user_household_id = link_store.user_households.create_user_household(
        principal=ALICE,
        association_input=UserHouseholdCreateFields(
            country_id="us",
            household_id=stored_household(link_store),
            name="Family of four",
        ),
    ).id
    unnamed_user_household_id = user_household(
        link_store, stored_household(link_store, {"age": {"2026": 41}})
    )
    first = linked_item(client, user_report_id, named_user_household_id)
    linked_item(client, other_user_report_id, named_user_household_id)

    at_first = shared_households(link_store, user_report_id)
    set_households_shown(client, user_report_id, shown=True)
    shown = shared_households(link_store, user_report_id)
    second = linked_item(client, user_report_id, unnamed_user_household_id)
    with_a_later_one = shared_households(link_store, user_report_id)
    with link_store.sessions.begin() as session:
        session.add(
            PublishedReport(
                user_report_id=user_report_id,
                report_id=report_id,
                slug="expanded-child-tax-credit",
                report_run_id=link_store.reports.economy_run_id,
                run_published_at=utc_now(),
                summary="What the reform costs",
                author_ids=["an-author"],
                tags=["us"],
                content=[],
            )
        )
    published = shared_households(link_store, user_report_id)
    set_households_shown(client, user_report_id, shown=False)
    hidden_while_published = shared_households(link_store, user_report_id)
    with link_store.sessions.begin() as session:
        session.delete(session.get_one(PublishedReport, user_report_id))
    hidden = shared_households(link_store, user_report_id)

    first_shared = shared_household(first, name="Family of four")
    second_shared = shared_household(second, name=None)
    assert at_first == []
    assert shown == [first_shared]
    assert with_a_later_one == published == [first_shared, second_shared]
    assert hidden_while_published == hidden == []
    # The setting is one association's: another one of the same report keeps
    # its households hidden, and the owner's own list never changes.
    assert shared_households(link_store, other_user_report_id) == []
    owners = listed(client, user_report_id).json()["result"]["items"]
    assert owners == [first, second]


def test_the_export_lists_the_principals_links_and_no_one_elses(
    link_store: LinkStore,
) -> None:
    alices_item = linked_item(
        client_for(link_store),
        user_report(link_store, link_store.reports.economy_id),
        user_household(link_store, stored_household(link_store)),
    )
    linked_item(
        client_for(link_store, BOB),
        user_report(link_store, link_store.reports.economy_id, principal=BOB),
        user_household(link_store, stored_household(link_store), principal=BOB),
    )
    accounts = V2AccountService(AccountDatabaseSession(link_store.sessions))
    client, _flask_calls = user_route_client(
        require_user=lambda: ALICE, v2_account_service_factory=lambda: accounts
    )

    response = client.get(f"/v2/me/export{COUNTRY}")

    assert response.status_code == 200, response.text
    assert response.json()["result"]["user_report_households"] == [alices_item]

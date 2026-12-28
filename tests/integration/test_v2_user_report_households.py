"""User-household associations linked to a society-wide user-report association.

On migrated PostgreSQL, ``/v2/user-reports/{user_report_id}/households``
links an owner's user-household association to their user-report association
for one year, through a household report of the household (or of its copy
into that year) under the society-wide report's policies and dynamics. The
routes run as API v1's runtime role, so its declared privileges cover every
statement: reading both associations, the report and the household, storing
a copy through the households service, locking both associations, and
inserting, updating and deleting the link rows (rule
``api.v2.runtime-privileges-tested-as-runtime-role``). A PATCH of either
association naming another report or household moves its links, locking
the associations and the link rows before it updates them, and deletes a
link that would repeat another for one year. The owner's
export lists the link rows. The read of a user-report association by its
link, with no credential, lists them only while the owner shows them
(``show_households``, set by a PATCH of the association), and deleting the
user-report association deletes them. What the simulation service writes for
a household report is stored by the database owner and read back as the
runtime role.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, select, update
from sqlmodel import col

from policyengine_api.constants import REPO
from policyengine_api.data.v2.models import (
    Household,
    Report,
    User,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
from policyengine_api.services.v2.households.types import (
    NativeHouseholdCreationInput,
)
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.published_reports.database_session import (
    PublishedReportDatabaseSession,
)
from policyengine_api.services.v2.published_reports.services import (
    V2PublishedReportService,
)
from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
)
from policyengine_api.services.v2.simulation_service.types import PackageVersions
from policyengine_api.services.v2.stored_reports.database_session import (
    StoredReportDatabaseSession,
)
from policyengine_api.services.v2.stored_reports.services import V2StoredReportService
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
    UserHouseholdUpdateInput,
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
from tests.fixtures.database_sessions import before_first_statement
from tests.fixtures.economy_results import us_economy_result
from tests.integration.stored_report_rows import (
    STARTED_AT,
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.integration.user_report_run_support import store_signed_in_user
from tests.unit.v2.user_report_household_support import (
    RUN_VERSIONS,
    StoringHouseholdReportCreator,
    us_household_document,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import default_legacy_references

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

    from fastapi.testclient import TestClient
    from httpx import Response
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from tests.integration.conftest import ManagedV2Roles
    from tests.integration.stored_report_rows import CatalogRows

COUNTRY = "?country_id=us"


@dataclass(frozen=True)
class SocietyWideReports:
    """An economy report of 2026 with a run, and one of 2027.

    ``baseline_only_id`` is an economy report of 2026 without a reform
    simulation, and ``window_id`` a budget window of 2026 to 2028.
    """

    economy_id: UUID
    economy_run_id: UUID
    later_economy_id: UUID
    baseline_only_id: UUID
    window_id: UUID


@dataclass(frozen=True)
class LinkServices:
    """The services the routes call, each acting as API v1's runtime role."""

    links: V2UserReportHouseholdService
    user_reports: V2UserReportService
    user_households: V2UserHouseholdService
    households: V2HouseholdService
    creator: StoringHouseholdReportCreator


@pytest.fixture
def owner_sessions(v2_owner_sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the database owner's Session factories, its schema migrated to head."""
    command.upgrade(Config(str(REPO / "alembic-v2.ini")), "head")
    return v2_owner_sessions


@pytest.fixture
def browsers(owner_sessions: sessionmaker[Session]) -> Iterator[list[UUID]]:
    """Signed-out browsers' user IDs; their users and associations go afterwards."""
    user_ids: list[UUID] = []
    yield user_ids
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.fixture
def catalog(
    owner_sessions: sessionmaker[Session], browsers: list[UUID]
) -> Iterator[CatalogRows]:
    """Store a US catalog; delete it after the associations and links naming it."""
    with owner_sessions.begin() as session:
        stored = store_catalog(session, "us")
    yield stored
    with owner_sessions.begin() as session:
        # A link row keeps its household report until its owner goes.
        session.execute(delete(User).where(User.id.in_(browsers)))
        delete_catalog(session, stored)


@pytest.fixture
def reports(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> SocietyWideReports:
    with owner_sessions.begin() as session:
        economy = store_report(session, catalog, year=2026)
        baseline_only_id = store_report(session, catalog, year=2026).report_id
        session.execute(
            update(Report)
            .where(col(Report.id) == baseline_only_id)
            .values(reform_simulation_id=None, policy_id=None)
        )
        return SocietyWideReports(
            economy_id=economy.report_id,
            economy_run_id=store_report_run(
                session, catalog, economy, RunSettings(RUN_VERSIONS)
            ).report_run_id,
            later_economy_id=store_report(session, catalog, year=2027).report_id,
            baseline_only_id=baseline_only_id,
            window_id=store_report(
                session, catalog, year=2026, budget_window_size=3
            ).report_id,
        )


@pytest.fixture
def services(
    owner_sessions: sessionmaker[Session],
    catalog: CatalogRows,
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> Iterator[LinkServices]:
    """Build the services as the runtime role; their household reports go afterwards."""
    runtime_sessions = v2_sessions_as_role(managed_v2_roles.runtime)
    creator = StoringHouseholdReportCreator(
        store_sessions=owner_sessions,
        reads=V2StoredReportService(
            StoredReportDatabaseSession(runtime_sessions),
            current_versions=lambda _country_id: PackageVersions(**RUN_VERSIONS),
        ),
        model_id=catalog.model_id,
        version_id=catalog.version_id,
    )
    households = V2HouseholdService(HouseholdDatabaseSession(runtime_sessions))
    yield LinkServices(
        links=V2UserReportHouseholdService(
            UserReportHouseholdDatabaseSession(runtime_sessions),
            reports=creator,
            households=households,
        ),
        user_reports=V2UserReportService(
            UserReportDatabaseSession(runtime_sessions), default_legacy_references()
        ),
        user_households=V2UserHouseholdService(
            UserHouseholdDatabaseSession(runtime_sessions)
        ),
        households=households,
        creator=creator,
    )
    # The catalog's cleanup deletes them, after the users whose links name them.
    catalog.report_ids.extend(creator.report_ids)
    catalog.simulation_ids.extend(creator.simulation_ids)


@pytest.fixture
def moving_services(
    services: LinkServices,
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> LinkServices:
    """Return the services, with PATCH services that move links, as the runtime role."""
    runtime_sessions = v2_sessions_as_role(managed_v2_roles.runtime)
    return replace(
        services,
        user_reports=V2UserReportService(
            UserReportDatabaseSession(runtime_sessions),
            default_legacy_references(),
            reports=services.creator,
            households=services.households,
        ),
        user_households=V2UserHouseholdService(
            UserHouseholdDatabaseSession(runtime_sessions),
            reports=services.creator,
            households=services.households,
        ),
    )


@dataclass(frozen=True)
class Browser:
    """A signed-out browser's client of the user routes, as the runtime role."""

    client: TestClient
    principal: UnauthenticatedPrincipal


def browser_for(services: LinkServices, browsers: list[UUID]) -> Browser:
    principal = UnauthenticatedPrincipal(user_id=uuid4())
    browsers.append(principal.user_id)
    client, _flask_calls = user_route_client(
        require_user=lambda: principal,
        v2_user_report_service_factory=lambda: services.user_reports,
        v2_user_household_service_factory=lambda: services.user_households,
        v2_user_report_household_service_factory=lambda: services.links,
    )
    return Browser(client=client, principal=principal)


def stored_household(
    services: LinkServices, catalog: CatalogRows, person_values: dict[str, Any]
) -> UUID:
    """Store a household of this test's own through the runtime role."""
    household_id = services.households.create_household(
        NativeHouseholdCreationInput(
            country_id="us",
            default_year=2026,
            household_data=us_household_document(
                person_values, source_name=uuid4().hex
            ),
        )
    ).item.id
    catalog.household_ids.append(household_id)
    return household_id


def created_id(response: Response) -> str:
    assert response.status_code == 201, response.text
    return response.json()["result"]["item"]["id"]


def user_household(client: TestClient, household_id: UUID) -> str:
    return created_id(
        client.post(
            f"/v2/user-households{COUNTRY}",
            json={"country_id": "us", "household_id": str(household_id)},
        )
    )


def user_report(client: TestClient, report_id: UUID, **fields: Any) -> str:
    return created_id(
        client.post(
            f"/v2/user-reports{COUNTRY}",
            json={"country_id": "us", "report_id": str(report_id), **fields},
        )
    )


def link(
    client: TestClient, user_report_id: str, user_household_id: str, **fields: Any
) -> Response:
    return client.post(
        f"/v2/user-reports/{user_report_id}/households{COUNTRY}",
        json={"user_household_id": user_household_id, **fields},
    )


def listed_items(client: TestClient, user_report_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/v2/user-reports/{user_report_id}/households{COUNTRY}")
    assert response.status_code == 200, response.text
    return response.json()["result"]["items"]


def test_a_household_is_linked_listed_given_another_run_and_unlinked(
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    services: LinkServices,
) -> None:
    client = browser_for(services, browsers).client
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    user_household_id = user_household(client, household_id)
    user_report_id = user_report(client, reports.economy_id)

    created = link(
        client, user_report_id, user_household_id, variables=["household_net_income"]
    )
    again = link(client, user_report_id, user_household_id)

    assert created.status_code == 201, created.text
    item = created.json()["result"]["item"]
    assert again.status_code == 200, again.text
    assert again.json()["result"]["item"] == item
    assert (item["year"], item["household_id"]) == (2026, str(household_id))
    assert listed_items(client, user_report_id) == [item]

    path = f"/v2/user-reports/{user_report_id}/households/{item['id']}{COUNTRY}"
    newer_run_id = services.creator.store_run(UUID(item["report_id"]))
    changed = client.patch(path, json={"current_run_id": str(newer_run_id)})
    refused = client.patch(path, json={"current_run_id": str(reports.economy_run_id)})

    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["item"]["current_run_id"] == str(newer_run_id)
    assert refused.status_code == 409, refused.text

    deleted = client.delete(path)

    assert deleted.status_code == 204, deleted.text
    assert listed_items(client, user_report_id) == []
    kept = client.get(f"/v2/user-households/{user_household_id}{COUNTRY}")
    assert kept.status_code == 200, kept.text


def test_a_copy_into_the_reports_year_is_stored_once_for_identical_links(
    owner_sessions: sessionmaker[Session],
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    services: LinkServices,
) -> None:
    client = browser_for(services, browsers).client
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    user_report_id = user_report(client, reports.later_economy_id)
    first_user_household_id = user_household(client, household_id)
    second_user_household_id = user_household(client, household_id)

    refused = link(client, user_report_id, first_user_household_id)
    first = link(client, user_report_id, first_user_household_id, copy_into_year=True)
    second = link(client, user_report_id, second_user_household_id, copy_into_year=True)

    assert refused.status_code == 409, refused.text
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_item = first.json()["result"]["item"]
    second_item = second.json()["result"]["item"]
    copy_id = UUID(first_item["household_id"])
    catalog.household_ids.append(copy_id)
    assert copy_id != household_id
    assert second_item["household_id"] == str(copy_id)
    assert first_item["year"] == 2027
    with owner_sessions() as session:
        copied = session.get(Household, copy_id)
        assert copied is not None
        assert copied.default_year == 2027
        assert copied.household_data["people"][0]["values"] == {"age": {"2027": 40}}


def test_a_link_whose_user_household_association_changed_meanwhile_is_refused(
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    services: LinkServices,
) -> None:
    browser = browser_for(services, browsers)
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    other_household_id = stored_household(services, catalog, {"age": {"2026": 41}})
    user_household_id = user_household(browser.client, household_id)
    user_report_id = user_report(browser.client, reports.economy_id)
    services.creator.before_answering.append(
        lambda: services.user_households.patch_user_household(
            principal=browser.principal,
            country_id="us",
            association_id=UUID(user_household_id),
            association_input=UserHouseholdUpdateInput(household_id=other_household_id),
        )
    )

    response = link(browser.client, user_report_id, user_household_id)

    assert response.status_code == 409, response.text
    assert listed_items(browser.client, user_report_id) == []


def test_a_user_report_association_naming_another_report_moves_its_link(
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    moving_services: LinkServices,
) -> None:
    client = browser_for(moving_services, browsers).client
    household_id = stored_household(moving_services, catalog, {"age": {"2026": 40}})
    user_report_id = user_report(client, reports.economy_id)
    created = link(
        client,
        user_report_id,
        user_household(client, household_id),
        variables=["household_net_income"],
    )
    assert created.status_code == 201, created.text
    item = created.json()["result"]["item"]
    moving_services.creator.requests.clear()

    response = client.patch(
        f"/v2/user-reports/{user_report_id}{COUNTRY}",
        json={"report_id": str(reports.baseline_only_id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["report_id"] == str(
        reports.baseline_only_id
    )
    [(report_input, requester)] = moving_services.creator.requests
    assert requester is not None
    assert report_input.household_id == household_id
    assert report_input.reform is None
    assert report_input.variables == ["household_net_income"]
    [moved] = listed_items(client, user_report_id)
    assert (moved["id"], moved["year"], moved["household_id"]) == (
        item["id"],
        2026,
        str(household_id),
    )
    assert moved["report_id"] != item["report_id"]
    assert moved["current_run_id"] != item["current_run_id"]


def test_a_report_of_another_year_moves_its_links_there_one_for_each_household(
    owner_sessions: sessionmaker[Session],
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    moving_services: LinkServices,
) -> None:
    """The unique key of a link, household and year holds while links move.

    One household is linked for 2026 and 2028, years the new report doesn't
    calculate, another for 2027, which it does, and for 2026.
    """
    client = browser_for(moving_services, browsers).client
    user_report_id = user_report(client, reports.window_id, budget_window_years=3)
    moving_household_id = stored_household(
        moving_services, catalog, {"age": {"2026": 40}}
    )
    staying_household_id = stored_household(
        moving_services, catalog, {"age": {"2026": 41}}
    )
    items: dict[tuple[UUID, int], dict[str, Any]] = {}
    for household_id, years in (
        (moving_household_id, (2026, 2028)),
        (staying_household_id, (2026, 2027)),
    ):
        user_household_id = user_household(client, household_id)
        for year in years:
            created = link(
                client,
                user_report_id,
                user_household_id,
                year=year,
                copy_into_year=True,
            )
            assert created.status_code == 201, created.text
            items[household_id, year] = created.json()["result"]["item"]

    response = client.patch(
        f"/v2/user-reports/{user_report_id}{COUNTRY}",
        json={"report_id": str(reports.later_economy_id), "budget_window_years": None},
    )
    remaining = {item["id"]: item for item in listed_items(client, user_report_id)}
    catalog.household_ids.extend(
        UUID(item["household_id"])
        for item in (*items.values(), *remaining.values())
        if UUID(item["household_id"]) not in catalog.household_ids
    )

    assert response.status_code == 200, response.text
    moved_item = items[moving_household_id, 2026]
    kept_item = items[staying_household_id, 2027]
    assert set(remaining) == {moved_item["id"], kept_item["id"]}
    assert {item["year"] for item in remaining.values()} == {2027}
    assert remaining[kept_item["id"]]["household_id"] == kept_item["household_id"]
    with owner_sessions() as session:
        copied = session.get(
            Household, UUID(remaining[moved_item["id"]]["household_id"])
        )
        assert copied is not None
        assert copied.default_year == 2027
        assert copied.household_data["people"][0]["values"] == {"age": {"2027": 40}}


def test_a_user_household_association_naming_another_household_moves_its_link(
    owner_sessions: sessionmaker[Session],
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    moving_services: LinkServices,
) -> None:
    client = browser_for(moving_services, browsers).client
    household_id = stored_household(moving_services, catalog, {"age": {"2026": 40}})
    other_household_id = stored_household(
        moving_services, catalog, {"age": {"2026": 41}}
    )
    user_household_id = user_household(client, household_id)
    user_report_id = user_report(client, reports.later_economy_id)
    created = link(client, user_report_id, user_household_id, copy_into_year=True)
    assert created.status_code == 201, created.text
    item = created.json()["result"]["item"]
    catalog.household_ids.append(UUID(item["household_id"]))

    response = client.patch(
        f"/v2/user-households/{user_household_id}{COUNTRY}",
        json={"household_id": str(other_household_id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["item"]["household_id"] == str(other_household_id)
    [moved] = listed_items(client, user_report_id)
    copy_id = UUID(moved["household_id"])
    catalog.household_ids.append(copy_id)
    assert copy_id not in {
        household_id,
        other_household_id,
        UUID(item["household_id"]),
    }
    assert (moved["id"], moved["year"]) == (item["id"], 2027)
    assert moved["report_id"] != item["report_id"]
    with owner_sessions() as session:
        copied = session.get(Household, copy_id)
        assert copied is not None
        assert copied.default_year == 2027
        assert copied.household_data["people"][0]["values"] == {"age": {"2027": 41}}


@pytest.fixture
def accounts(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> V2AccountService:
    """Build the account service, whose export lists the links, as the runtime role."""
    return V2AccountService(
        AccountDatabaseSession(v2_sessions_as_role(managed_v2_roles.runtime))
    )


def test_the_export_lists_the_links_and_the_shared_read_none(
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    services: LinkServices,
    accounts: V2AccountService,
) -> None:
    browser = browser_for(services, browsers)
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    user_household_id = created_id(
        browser.client.post(
            f"/v2/user-households{COUNTRY}",
            json={
                "country_id": "us",
                "household_id": str(household_id),
                "name": "Family of four",
            },
        )
    )
    user_report_id = user_report(browser.client, reports.economy_id)
    created = link(browser.client, user_report_id, user_household_id)
    assert created.status_code == 201, created.text
    item = created.json()["result"]["item"]
    reader, _flask_calls = user_route_client(
        require_user=None,
        v2_user_report_service_factory=lambda: services.user_reports,
    )
    owner, _owner_flask_calls = user_route_client(
        require_user=lambda: browser.principal,
        v2_account_service_factory=lambda: accounts,
    )

    shared = reader.get(f"/v2/shared-reports/{user_report_id}{COUNTRY}")
    exported = owner.get(f"/v2/me/export{COUNTRY}")

    assert shared.status_code == 200, shared.text
    assert shared.json()["result"]["item"]["households"] == []
    assert exported.status_code == 200, exported.text
    assert exported.json()["result"]["user_report_households"] == [item]


@dataclass(frozen=True)
class PublishableReport:
    """An author's named saved report with a succeeded run, and its author's client."""

    client: TestClient
    user_report_id: str
    publish: Callable[[], object]
    withdraw: Callable[[], object]


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Return Session factories of the runtime role, apart from the services' own."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


@pytest.fixture
def publishable(
    owner_sessions: sessionmaker[Session],
    browsers: list[UUID],
    catalog: CatalogRows,
    services: LinkServices,
    runtime_sessions: sessionmaker[Session],
) -> PublishableReport:
    author, author_id = store_signed_in_user(
        runtime_sessions, owner_sessions, user_type="author"
    )
    browsers.append(author_id)
    with owner_sessions.begin() as session:
        report = store_report(session, catalog, year=2026)
        run_id = store_report_run(
            session,
            catalog,
            report,
            RunSettings(RUN_VERSIONS, status="succeeded", created_at=STARTED_AT),
            result=us_economy_result(),
        ).report_run_id
    client, _flask_calls = user_route_client(
        require_user=lambda: author,
        v2_user_report_service_factory=lambda: services.user_reports,
        v2_user_household_service_factory=lambda: services.user_households,
        v2_user_report_household_service_factory=lambda: services.links,
    )
    user_report_id = created_id(
        client.post(
            f"/v2/user-reports{COUNTRY}",
            json={
                "country_id": "us",
                "report_id": str(report.report_id),
                "name": "Expanded child tax credit",
            },
        )
    )
    pages = V2PublishedReportService(
        PublishedReportDatabaseSession(runtime_sessions), reports=services.creator.reads
    )
    page = PublicationCreateInput.model_validate(
        {
            "run_id": str(run_id),
            "slug": f"child-tax-credit-{uuid4().hex}",
            "summary": "What a larger child tax credit costs.",
            "author_ids": ["an-author"],
            "tags": ["us"],
            "content": [{"type": "output", "output": "budgetary_impact"}],
        }
    )
    return PublishableReport(
        client=client,
        user_report_id=user_report_id,
        publish=lambda: pages.publish_report(
            principal=author,
            country_id="us",
            user_report_id=UUID(user_report_id),
            publication_input=page,
        ),
        withdraw=lambda: pages.withdraw_publication(
            principal=author, country_id="us", user_report_id=UUID(user_report_id)
        ),
    )


def shared_households(
    user_reports: V2UserReportService, user_report_id: str
) -> Sequence[Any]:
    """Return the households the user-report association's link lists."""
    return user_reports.get_shared_user_report(
        country_id="us", association_id=UUID(user_report_id)
    ).households


def send_households_shown(
    client: TestClient, user_report_id: str, *, shown: bool
) -> Response:
    """Send whether the user-report association's link lists its households."""
    return client.patch(
        f"/v2/user-reports/{user_report_id}{COUNTRY}", json={"show_households": shown}
    )


def owners_reads(client: TestClient, user_report_id: str) -> list[dict[str, Any]]:
    """Return the owner's read of the association and its entry in their list."""
    read = client.get(f"/v2/user-reports/{user_report_id}{COUNTRY}")
    listed = client.get(f"/v2/user-reports{COUNTRY}")
    assert read.status_code == 200, read.text
    assert listed.status_code == 200, listed.text
    return [
        read.json()["result"]["item"],
        *[
            item
            for item in listed.json()["result"]["items"]
            if item["id"] == user_report_id
        ],
    ]


def test_an_owner_shows_and_hides_a_reports_households(
    browsers: list[UUID], reports: SocietyWideReports, services: LinkServices
) -> None:
    """Each of the owner's reads gives the value sent last; nobody else sends it."""
    owner = browser_for(services, browsers).client
    # Another browser with a saved report of its own, so that its user exists.
    other_browser = browser_for(services, browsers).client
    user_report(other_browser, reports.economy_id)
    user_report_id = user_report(owner, reports.economy_id)

    reads = [owners_reads(owner, user_report_id)]
    answers = []
    for shown in (True, False):
        sent = send_households_shown(owner, user_report_id, shown=shown)
        assert sent.status_code == 200, sent.text
        answers.append(sent.json()["result"]["item"]["show_households"])
        refused = send_households_shown(other_browser, user_report_id, shown=not shown)
        assert refused.status_code == 404, refused.text
        reads.append(owners_reads(owner, user_report_id))

    assert answers == [True, False]
    assert [[item["show_households"] for item in items] for items in reads] == [
        [False, False],
        [True, True],
        [False, False],
    ]


def test_the_shared_read_lists_the_households_only_while_their_owner_shows_them(
    catalog: CatalogRows, services: LinkServices, publishable: PublishableReport
) -> None:
    """In the order they were added, published or not, with one added later."""
    client, user_report_id = publishable.client, publishable.user_report_id
    household_ids = [
        stored_household(services, catalog, {"age": {"2026": age}}) for age in (40, 41)
    ]
    user_household_ids = [
        user_household(client, household_id) for household_id in household_ids
    ]

    def shared() -> list[UUID]:
        return [
            household.household_id
            for household in shared_households(services.user_reports, user_report_id)
        ]

    def show(*, shown: bool) -> None:
        sent = send_households_shown(client, user_report_id, shown=shown)
        assert sent.status_code == 200, sent.text

    created = link(client, user_report_id, user_household_ids[0])
    assert created.status_code == 201, created.text
    at_first = shared()
    show(shown=True)
    shown = shared()
    publishable.publish()
    added = link(client, user_report_id, user_household_ids[1])
    assert added.status_code == 201, added.text
    published = shared()
    show(shown=False)
    hidden_while_published = shared()
    publishable.withdraw()
    hidden = shared()
    show(shown=True)
    shown_again = shared()

    assert at_first == hidden_while_published == hidden == []
    assert shown == household_ids[:1]
    assert published == shown_again == household_ids
    assert listed_items(client, user_report_id) == [
        response.json()["result"]["item"] for response in (created, added)
    ]


def test_a_shared_read_lists_no_household_added_after_its_owner_hid_them(
    catalog: CatalogRows,
    services: LinkServices,
    publishable: PublishableReport,
    runtime_sessions: sessionmaker[Session],
) -> None:
    """The owner hides them and adds one just before the read's own link query."""
    client, user_report_id = publishable.client, publishable.user_report_id
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    user_household_id = user_household(client, household_id)
    shown = send_households_shown(client, user_report_id, shown=True)
    assert shown.status_code == 200, shown.text
    reader = V2UserReportService(UserReportDatabaseSession(runtime_sessions))
    statuses: list[int] = []

    def hide_and_link() -> None:
        hidden = send_households_shown(client, user_report_id, shown=False)
        added = link(client, user_report_id, user_household_id)
        statuses.extend((hidden.status_code, added.status_code))

    with before_first_statement(
        runtime_sessions, "FROM user_report_user_households", hide_and_link
    ):
        households = shared_households(reader, user_report_id)

    assert statuses == [200, 201]
    assert len(listed_items(client, user_report_id)) == 1
    assert households == ()


def test_deleting_a_user_report_association_deletes_its_links_only(
    owner_sessions: sessionmaker[Session],
    browsers: list[UUID],
    catalog: CatalogRows,
    reports: SocietyWideReports,
    services: LinkServices,
) -> None:
    client = browser_for(services, browsers).client
    household_id = stored_household(services, catalog, {"age": {"2026": 40}})
    user_household_id = user_household(client, household_id)
    user_report_id = user_report(client, reports.economy_id)
    created = link(client, user_report_id, user_household_id)
    assert created.status_code == 201, created.text

    deleted = client.delete(f"/v2/user-reports/{user_report_id}{COUNTRY}")

    assert deleted.status_code == 204, deleted.text
    listed = client.get(f"/v2/user-households{COUNTRY}")
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["result"]["items"]] == [
        user_household_id
    ]
    with owner_sessions() as session:
        remaining_links = session.execute(
            select(func.count())
            .select_from(UserReportUserHousehold)
            .where(col(UserReportUserHousehold.user_report_id) == UUID(user_report_id))
        ).scalar_one()
    assert remaining_links == 0

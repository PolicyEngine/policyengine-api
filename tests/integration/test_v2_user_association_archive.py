"""Archiving a person's user associations of the four kinds, and bringing them back.

Each of the four kinds of user association records whether its owner archived
it (``archived``, F3 · 1): app v3 takes an archived item out of the owner's
lists, and the row, its ID, its links to other rows and, for a report, its
link stay. ``PATCH`` on the association's item path sets it, true or false.
The owner's reads, of the item and of the list, say it, and so do the two
reads anyone may make of a report: ``GET /v2/shared-reports/{id}`` and
``GET /v2/published-reports/{id}`` (``saved_report.archived``). Archiving
changes only that association: the base record it names, another person's
association of the same base record, a user-report association linking an
archived user-policy association, and an archived user-household
association's links to society-wide reports stay as they were. A team report
belongs to no person, so it can't be archived (400).

The routes run as API v1's runtime role on migrated PostgreSQL, and a team
report's server sends a real RS256 token from API v1's own Auth0 tenant
(``credential_token_support``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import delete, select
from sqlmodel import col

from policyengine_api.data.v2.models import (
    Dynamic,
    Household,
    Policy,
    Report,
    User,
    UserReportAssociation,
    UserReportUserHousehold,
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
from policyengine_api.services.v2.stored_reports.database_session import (
    StoredReportDatabaseSession,
)
from policyengine_api.services.v2.stored_reports.services import V2StoredReportService
from policyengine_api.services.v2.user_dynamics.database_session import (
    UserDynamicDatabaseSession,
)
from policyengine_api.services.v2.user_dynamics.services import V2UserDynamicService
from policyengine_api.services.v2.user_households.database_session import (
    UserHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_households.services import (
    V2UserHouseholdService,
)
from policyengine_api.services.v2.user_policies.database_session import (
    UserPolicyDatabaseSession,
)
from policyengine_api.services.v2.user_policies.services import V2UserPolicyService
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from tests.fixtures.economy_results import us_economy_result
from tests.fixtures.integration.alembic_v2 import alembic_v2_config
from tests.integration.simulation_rows import add_row
from tests.integration.stored_report_rows import (
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.integration.user_report_run_support import (
    CURRENT_VERSIONS,
    current_versions,
    store_signed_in_user,
)
from tests.unit.credential_token_support import (
    ALLOWED_CLIENT_ID,
    SERVER_ACCESS_PERMISSION,
    bearer,
    configure_credentials,
    server_token,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import default_legacy_references

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from fastapi.testclient import TestClient
    from httpx import Response
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from policyengine_api.services.v2.identity.types import AccountPrincipal
    from tests.integration.conftest import ManagedV2Roles
    from tests.integration.stored_report_rows import CatalogRows

USER_REPORTS = "/v2/user-reports"
USER_POLICIES = "/v2/user-policies"
USER_HOUSEHOLDS = "/v2/user-households"
USER_DYNAMICS = "/v2/user-dynamics"
TEAM_REPORTS = "/v2/team-reports"
SHARED_REPORTS = "/v2/shared-reports"
PUBLISHED_REPORTS = "/v2/published-reports"
COUNTRY = "?country_id=us"
TEAM_REPORT_PERMISSION = "team_reports:write"
TEAM_REPORT_ARCHIVE_MESSAGE = "A team report can't be archived"
# The year of the stored economy report, which a household link calculates.
LINK_YEAR = 2026


@dataclass(frozen=True)
class BaseRecords:
    """The base records the associations name, stored by the database owner.

    ``report_id`` is an economy report and ``run_id`` its succeeded run.
    ``household_report_id`` is a household report of ``household_id``, and
    ``household_run_id`` its run, which a household link names.
    """

    report_id: UUID
    run_id: UUID
    policy_id: UUID
    household_id: UUID
    dynamic_id: UUID
    household_report_id: UUID
    household_run_id: UUID

    def creation_bodies(self) -> dict[str, dict[str, Any]]:
        """Return a body that creates an association of each kind, by its path."""
        return {
            USER_REPORTS: {
                "country_id": "us",
                "report_id": str(self.report_id),
                "current_run_id": str(self.run_id),
                "name": "HB 1 as introduced",
            },
            USER_POLICIES: {
                "country_id": "us",
                "policy_id": str(self.policy_id),
                "name": "Flat tax",
            },
            USER_HOUSEHOLDS: {
                "country_id": "us",
                "household_id": str(self.household_id),
                "name": "Family of four",
            },
            USER_DYNAMICS: {
                "country_id": "us",
                "dynamic_id": str(self.dynamic_id),
                "name": "Labor supply responses",
            },
        }


@dataclass(frozen=True)
class CreatedRows:
    """Users and team reports a test creates, deleted before the catalog."""

    user_ids: list[UUID] = field(default_factory=list)
    team_report_ids: list[UUID] = field(default_factory=list)


@dataclass(frozen=True)
class ArchiveServices:
    """The services the routes call, each acting as API v1's runtime role."""

    user_reports: V2UserReportService
    user_policies: V2UserPolicyService
    user_households: V2UserHouseholdService
    user_dynamics: V2UserDynamicService
    published_reports: V2PublishedReportService


@pytest.fixture
def owner_sessions(
    v2_owner_sessions: sessionmaker[Session],
) -> Iterator[sessionmaker[Session]]:
    """Yield the owner's Session factories on a database at head; leave it at head."""
    command.upgrade(alembic_v2_config(), "head")
    try:
        yield v2_owner_sessions
    finally:
        command.upgrade(alembic_v2_config(), "head")


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Return Session factories acting as API v1's runtime role."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


@pytest.fixture
def catalog(owner_sessions: sessionmaker[Session]) -> Iterator[CatalogRows]:
    """Store a US catalog; delete its dynamics and then the catalog afterwards."""
    with owner_sessions.begin() as session:
        stored = store_catalog(session, "us")
    yield stored
    with owner_sessions.begin() as session:
        session.execute(
            delete(Dynamic).where(
                col(Dynamic.tax_benefit_model_version_id) == stored.version_id
            )
        )
        delete_catalog(session, stored)


@pytest.fixture
def created(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> Iterator[CreatedRows]:
    """Collect what the test creates; delete it, and so the users' associations.

    Deleting a user deletes their associations, their household links and
    their published reports, so the catalog can then be deleted.
    """
    del catalog  # Set up first, so torn down after these rows.
    rows = CreatedRows()
    yield rows
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(col(User.id).in_(rows.user_ids)))
        session.execute(
            delete(UserReportAssociation).where(
                col(UserReportAssociation.id).in_(rows.team_report_ids)
            )
        )


def _store_household(session: Session, catalog: CatalogRows) -> UUID:
    """Store a household in the catalog's country; ``delete_catalog`` removes it."""
    household_id = uuid4()
    add_row(
        session,
        Household,
        id=household_id,
        country_id=catalog.country,
        household_data={},
        canonicalization_version=1,
        content_hash=uuid4().hex * 2,
    )
    catalog.household_ids.append(household_id)
    return household_id


def _store_dynamic(session: Session, catalog: CatalogRows) -> UUID:
    """Store a dynamic on the catalog's version; the ``catalog`` fixture deletes it."""
    dynamic_id = uuid4()
    add_row(
        session,
        Dynamic,
        id=dynamic_id,
        country_id=catalog.country,
        tax_benefit_model_id=catalog.model_id,
        tax_benefit_model_version_id=catalog.version_id,
        canonicalization_version=1,
        content_hash=uuid4().hex * 2,
    )
    return dynamic_id


@pytest.fixture
def records(owner_sessions: sessionmaker[Session], catalog: CatalogRows) -> BaseRecords:
    """Store the report, policy, household and dynamic the associations name."""
    settings = RunSettings(versions=CURRENT_VERSIONS, status="succeeded")
    with owner_sessions.begin() as session:
        economy = store_report(session, catalog)
        household_id = _store_household(session, catalog)
        household_report = store_report(session, catalog, household_id=household_id)
        return BaseRecords(
            report_id=economy.report_id,
            run_id=store_report_run(
                session, catalog, economy, settings, result=us_economy_result()
            ).report_run_id,
            policy_id=catalog.policy_id,
            household_id=household_id,
            dynamic_id=_store_dynamic(session, catalog),
            household_report_id=household_report.report_id,
            household_run_id=store_report_run(
                session, catalog, household_report, settings
            ).report_run_id,
        )


@dataclass(frozen=True)
class ArchiveCase:
    """The database, the base records, the services and the clients one test uses."""

    owner_sessions: sessionmaker[Session]
    runtime_sessions: sessionmaker[Session]
    created: CreatedRows
    records: BaseRecords
    services: ArchiveServices
    team_client: TestClient
    team_headers: dict[str, str]

    def browser(self) -> tuple[TestClient, UUID]:
        """Serve the routes to a new signed-out browser; return it and its user ID."""
        browser = UnauthenticatedPrincipal(user_id=uuid4())
        self.created.user_ids.append(browser.user_id)
        return self.client_for(browser), browser.user_id

    def author(self) -> tuple[TestClient, AccountPrincipal]:
        """Serve the routes to a new signed-in author; return it and its principal."""
        principal, user_id = store_signed_in_user(
            self.runtime_sessions, self.owner_sessions, user_type="author"
        )
        self.created.user_ids.append(user_id)
        return self.client_for(principal), principal

    def client_for(self, principal: AccountPrincipal | None) -> TestClient:
        """Serve the routes to ``principal``; with None, to a reader without one."""
        client, _flask_calls = user_route_client(
            require_user=None if principal is None else lambda: principal,
            v2_user_report_service_factory=lambda: self.services.user_reports,
            v2_user_policy_service_factory=lambda: self.services.user_policies,
            v2_user_household_service_factory=lambda: self.services.user_households,
            v2_user_dynamic_service_factory=lambda: self.services.user_dynamics,
            v2_published_report_service_factory=(
                lambda: self.services.published_reports
            ),
        )
        return client

    def publish(self, principal: AccountPrincipal, user_report_id: str) -> None:
        """Publish the author's user-report association at the report's run."""
        self.services.published_reports.publish_report(
            principal=principal,
            country_id="us",
            user_report_id=UUID(user_report_id),
            publication_input=PublicationCreateInput.model_validate(
                {
                    "run_id": str(self.records.run_id),
                    "slug": f"hb-1-{uuid4().hex}",
                    "summary": "What HB 1 costs.",
                    "author_ids": ["nikhil-woodruff"],
                    "tags": ["us"],
                    "content": [{"type": "output", "output": "budgetary_impact"}],
                }
            ),
        )

    def link_household(
        self, owner_id: UUID, *, user_report_id: str, user_household_id: str
    ) -> UUID:
        """Link a user-household association to a user-report association.

        The row is stored by the database owner, as the link routes would
        store it after the simulation service calculated the household report.
        """
        link_id = uuid4()
        with self.owner_sessions.begin() as session:
            add_row(
                session,
                UserReportUserHousehold,
                id=link_id,
                user_report_id=UUID(user_report_id),
                user_household_id=UUID(user_household_id),
                user_id=owner_id,
                country_id="us",
                year=LINK_YEAR,
                report_id=self.records.household_report_id,
                current_report_run_id=self.records.household_run_id,
            )
        return link_id

    def link_ids(self, user_household_id: str) -> list[UUID]:
        """Return the IDs of the household links of a user-household association."""
        with self.owner_sessions() as session:
            return list(
                session.scalars(
                    select(col(UserReportUserHousehold.id)).where(
                        col(UserReportUserHousehold.user_household_id)
                        == UUID(user_household_id)
                    )
                )
            )

    def base_rows(self) -> dict[str, dict[str, Any]]:
        """Return every column of the report, policy, household and dynamic."""
        named = {
            "report": (Report, self.records.report_id),
            "policy": (Policy, self.records.policy_id),
            "household": (Household, self.records.household_id),
            "dynamic": (Dynamic, self.records.dynamic_id),
        }
        with self.owner_sessions() as session:
            rows = {
                name: session.get(model, row_id)
                for name, (model, row_id) in named.items()
            }
            return {
                name: row.model_dump() for name, row in rows.items() if row is not None
            }


@pytest.fixture
def case(
    monkeypatch: pytest.MonkeyPatch,
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    created: CreatedRows,
    records: BaseRecords,
) -> ArchiveCase:
    """Serve the routes, with the services' Sessions acting as the runtime role."""
    configure_credentials(monkeypatch)
    services = ArchiveServices(
        user_reports=V2UserReportService(
            UserReportDatabaseSession(runtime_sessions), default_legacy_references()
        ),
        user_policies=V2UserPolicyService(
            UserPolicyDatabaseSession(runtime_sessions), default_legacy_references()
        ),
        user_households=V2UserHouseholdService(
            UserHouseholdDatabaseSession(runtime_sessions)
        ),
        user_dynamics=V2UserDynamicService(
            UserDynamicDatabaseSession(runtime_sessions)
        ),
        published_reports=V2PublishedReportService(
            PublishedReportDatabaseSession(runtime_sessions),
            reports=V2StoredReportService(
                StoredReportDatabaseSession(runtime_sessions),
                current_versions=current_versions,
            ),
        ),
    )
    team_client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: services.user_reports
    )
    # Every server needs the server access permission; a team server also
    # needs the team-report permission.
    token = server_token(
        ALLOWED_CLIENT_ID, scope=f"{SERVER_ACCESS_PERMISSION} {TEAM_REPORT_PERMISSION}"
    )
    return ArchiveCase(
        owner_sessions=owner_sessions,
        runtime_sessions=runtime_sessions,
        created=created,
        records=records,
        services=services,
        team_client=team_client,
        team_headers={"Authorization": bearer(token)},
    )


def created_item(response: Response) -> dict[str, Any]:
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def read_item(response: Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def read_items(response: Response) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["result"]["items"]
    return items


def owner_reads(
    owner: TestClient, collection: str, association_id: str
) -> list[dict[str, Any]]:
    """Return the owner's read of the association and its entry in the list."""
    listed = read_items(owner.get(f"{collection}{COUNTRY}"))
    return [
        read_item(owner.get(f"{collection}/{association_id}{COUNTRY}")),
        *[item for item in listed if item["id"] == association_id],
    ]


def archive(
    owner: TestClient, collection: str, association_id: str, *, archived: bool
) -> dict[str, Any]:
    """Send ``PATCH {"archived": ...}`` for the association; return its answer."""
    return read_item(
        owner.patch(
            f"{collection}/{association_id}{COUNTRY}", json={"archived": archived}
        )
    )


def assert_archived_and_brought_back(case: ArchiveCase, collection: str) -> None:
    """Archive a new association of the collection's kind, then bring it back.

    The answer to each ``PATCH``, the owner's read of the item and its entry in
    the owner's list all give the value just sent.
    """
    owner, _owner_id = case.browser()
    item = created_item(
        owner.post(
            f"{collection}{COUNTRY}", json=case.records.creation_bodies()[collection]
        )
    )
    assert item.get("archived") is False

    seen = []
    for archived in (True, False):
        answer = archive(owner, collection, item["id"], archived=archived)
        reads = owner_reads(owner, collection, item["id"])
        seen.append([read.get("archived") for read in [answer, *reads]])

    assert seen == [[True] * 3, [False] * 3]


def test_a_user_report_can_be_archived_and_brought_back(case: ArchiveCase) -> None:
    assert_archived_and_brought_back(case, USER_REPORTS)


def test_a_user_policy_can_be_archived_and_brought_back(case: ArchiveCase) -> None:
    assert_archived_and_brought_back(case, USER_POLICIES)


def test_a_user_household_can_be_archived_and_brought_back(case: ArchiveCase) -> None:
    assert_archived_and_brought_back(case, USER_HOUSEHOLDS)


def test_a_user_dynamic_can_be_archived_and_brought_back(case: ArchiveCase) -> None:
    assert_archived_and_brought_back(case, USER_DYNAMICS)


def test_shared_and_published_reads_say_whether_the_report_is_archived(
    case: ArchiveCase,
) -> None:
    """Anyone reading the report's link or its public page sees the owner's choice.

    Neither read needs a credential, and archiving a published report is
    allowed: its page stays published.
    """
    author, principal = case.author()
    item = created_item(
        author.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.records.creation_bodies()[USER_REPORTS],
        )
    )
    case.publish(principal, item["id"])
    reader = case.client_for(None)

    seen = []
    for archived in (True, False):
        archive(author, USER_REPORTS, item["id"], archived=archived)
        shared = read_item(reader.get(f"{SHARED_REPORTS}/{item['id']}{COUNTRY}"))
        published = read_item(reader.get(f"{PUBLISHED_REPORTS}/{item['id']}{COUNTRY}"))
        seen.append((shared.get("archived"), published["saved_report"].get("archived")))

    assert seen == [(True, True), (False, False)]


def test_archiving_changes_only_the_association(case: ArchiveCase) -> None:
    """Archiving one association of each kind leaves every other row as it was.

    The report, policy, household and dynamic read as before. Another
    person's association of each keeps ``archived`` false. A user-report
    association naming the archived user-policy association keeps its own
    ``archived`` false and its ``user_policy_id``, and the archived
    user-household association keeps its link to a society-wide user-report
    association, which the report's shared read still lists.
    """
    owner, owner_id = case.browser()
    other_person, _other_id = case.browser()
    bodies = case.records.creation_bodies()
    owned = {
        collection: created_item(owner.post(f"{collection}{COUNTRY}", json=body))
        for collection, body in bodies.items()
    }
    others = {
        collection: created_item(other_person.post(f"{collection}{COUNTRY}", json=body))
        for collection, body in bodies.items()
    }
    reform_report = created_item(
        owner.post(
            f"{USER_REPORTS}{COUNTRY}",
            json={**bodies[USER_REPORTS], "user_policy_id": owned[USER_POLICIES]["id"]},
        )
    )
    link_id = case.link_household(
        owner_id,
        user_report_id=reform_report["id"],
        user_household_id=owned[USER_HOUSEHOLDS]["id"],
    )
    base_rows = case.base_rows()

    archived = [
        archive(owner, collection, item["id"], archived=True).get("archived")
        for collection, item in owned.items()
    ]

    assert archived == [True] * 4
    assert case.base_rows() == base_rows
    assert len(base_rows) == 4
    assert [
        read_item(other_person.get(f"{collection}/{item['id']}{COUNTRY}")).get(
            "archived"
        )
        for collection, item in others.items()
    ] == [False] * 4
    linked = read_item(owner.get(f"{USER_REPORTS}/{reform_report['id']}{COUNTRY}"))
    assert (linked.get("archived"), linked["user_policy_id"]) == (
        False,
        owned[USER_POLICIES]["id"],
    )
    assert case.link_ids(owned[USER_HOUSEHOLDS]["id"]) == [link_id]
    shared = read_item(
        case.client_for(None).get(f"{SHARED_REPORTS}/{reform_report['id']}{COUNTRY}")
    )
    assert [household["id"] for household in shared["households"]] == [str(link_id)]


# An API v1 report number that no API v1 report has.
UNKNOWN_API_V1_REPORT_ID = 987_654_321


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"archived": True}, id="archived"),
        pytest.param({"archived": False}, id="not-archived"),
        pytest.param({"archived": True, "name": "Renamed"}, id="with-a-name"),
        # The refusal comes before API v1 is asked for the report.
        pytest.param(
            {"archived": True, "legacy_report_id": UNKNOWN_API_V1_REPORT_ID},
            id="with-an-unknown-api-v1-report",
        ),
        # And before the saved-reform link is checked.
        pytest.param(
            {"archived": True, "user_policy_id": str(uuid4())},
            id="with-a-saved-reform-link",
        ),
    ],
)
def test_a_team_report_cannot_be_archived(
    case: ArchiveCase, update: dict[str, Any]
) -> None:
    """A team report belongs to no person's list, so archiving it is refused (400).

    The refusal comes first, whatever else the update sends, and changes
    nothing.
    """
    body = case.records.creation_bodies()[USER_REPORTS]
    item = created_item(
        case.team_client.post(
            f"{TEAM_REPORTS}{COUNTRY}", json=body, headers=case.team_headers
        )
    )
    case.created.team_report_ids.append(UUID(item["id"]))

    response = case.team_client.patch(
        f"{TEAM_REPORTS}/{item['id']}{COUNTRY}",
        json=update,
        headers=case.team_headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["message"] == TEAM_REPORT_ARCHIVE_MESSAGE
    team_report = read_item(
        case.team_client.get(
            f"{TEAM_REPORTS}/{item['id']}{COUNTRY}", headers=case.team_headers
        )
    )
    assert team_report == item

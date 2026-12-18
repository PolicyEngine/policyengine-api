"""Team reports: user-report associations with no user, on migrated PostgreSQL.

PolicyEngine's own servers set up reports the team shares, such as one per
bill the state-legislative tracker scores, that belong to no person. A server
whose client-credentials token carries the team-report permission creates,
reads, changes and deletes them through ``/v2/team-reports``, which runs the
same ``V2UserReportService`` functions as ``/v2/user-reports`` with no user.
The row records the creating server's client ID, and only that server reads,
changes or deletes it there, as only a user does so with their own
associations. A team report's ID
is its link, read without a credential through
``GET /v2/shared-reports/{id}`` as a user's association is, and no user's
listing holds it.

Each test compares a team report with the same user-report association
saved by a signed-out browser, the user-owned case the routes already serve.
The routes run as API v1's runtime role, and the server's token is a real
RS256 token from API v1's own Auth0 tenant (``credential_token_support``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlmodel import col

from policyengine_api.constants import REPO
from policyengine_api.data.v2.models import (
    Household,
    User,
    UserHouseholdAssociation,
    UserPolicy,
    UserReportAssociation,
    UserReportUserHousehold,
)
from policyengine_api.services.v2.identity.database_connectors.updates import (
    reassign_user_associations,
)
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.saved_record_migration.database_connectors import (
    reads as saved_record_migration_reads,
)
from policyengine_api.services.v2.saved_record_migration.database_connectors import (
    updates as saved_record_migration_updates,
)
from policyengine_api.services.v2.saved_record_migration.transformations import (
    pending_saved_report,
)
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from tests.integration.simulation_rows import add_row, refused
from tests.integration.stored_report_rows import (
    RunSettings,
    delete_catalog,
    store_budget_window_run,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.unit.credential_token_support import (
    ALLOWED_CLIENT_ID,
    SECOND_ALLOWED_CLIENT_ID,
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

    from tests.integration.conftest import ManagedV2Roles
    from tests.integration.stored_report_rows import CatalogRows

VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}
USER_REPORTS = "/v2/user-reports"
TEAM_REPORTS = "/v2/team-reports"
SHARED_REPORTS = "/v2/shared-reports"
COUNTRY = "?country_id=us"
# The permission D8 · 2 defines in both of API v1's Auth0 tenants.
TEAM_REPORT_PERMISSION = "team_reports:write"
# Columns a team report and a user's association of the same report differ in.
# Who holds a row and when it was written: a team report's last_run_at is
# the time it was saved, a user's the user's newest request for a run. A team
# report's runs change only when its server chooses (owner_chooses_run),
# while a signed-out browser's change by themselves.
COLUMNS_THAT_DIFFER = {
    "id",
    "user_id",
    "created_by_client_id",
    "created_at",
    "updated_at",
    "last_run_at",
    "owner_chooses_run",
}
# Fields of a shared read that differ between two associations of one report,
# with last_run_at and owner_chooses_run as in COLUMNS_THAT_DIFFER.
SHARED_FIELDS_THAT_DIFFER = {
    "id",
    "created_at",
    "updated_at",
    "last_run_at",
    "owner_chooses_run",
}
GROWTH_SETTINGS = {
    "path": "gov.irs.credits.ctc.refundable.individual_max",
    "growth": "gov.bls.cpi.cpi_u",
    "growth_start": 2027,
    "growth_base": 2026,
    "growth_round_to": 100,
    "growth_round": "down",
}
VALIDATION = {"matched_at": "2026-02-01T12:00:00Z", "map_model_version": "1"}
# An API v1 report output that default_legacy_references says exists in the US.
API_V1_REPORT_ID = 615
# Another API v1 report output that default_legacy_references says exists.
OTHER_API_V1_REPORT_ID = 616
# An API v1 report number that default_legacy_references says the US lacks.
UNKNOWN_API_V1_REPORT_ID = 999


@dataclass(frozen=True)
class ReportWithRuns:
    """An economy report with two runs, and another report with one."""

    report_id: UUID
    run_id: UUID
    newer_run_id: UUID
    other_report_id: UUID
    other_run_id: UUID


@pytest.fixture
def owner_sessions(v2_owner_sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the database owner's Session factories, its schema migrated to head."""
    command.upgrade(Config(str(REPO / "alembic-v2.ini")), "head")
    return v2_owner_sessions


@dataclass(frozen=True)
class CreatedRows:
    """Users and team reports a test creates, deleted before the catalog."""

    browser_user_ids: list[UUID] = field(default_factory=list)
    team_report_ids: list[UUID] = field(default_factory=list)


@pytest.fixture
def catalog(owner_sessions: sessionmaker[Session]) -> Iterator[CatalogRows]:
    """Store a US catalog, deleted after the associations that name its reports."""
    with owner_sessions.begin() as session:
        stored = store_catalog(session, "us")
    yield stored
    with owner_sessions.begin() as session:
        delete_catalog(session, stored)


@pytest.fixture
def created(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> Iterator[CreatedRows]:
    """Collect what the test creates; delete it, and so the users' associations."""
    del catalog  # Set up first, so torn down after these rows.
    rows = CreatedRows()
    yield rows
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(col(User.id).in_(rows.browser_user_ids)))
        session.execute(
            delete(UserReportAssociation).where(
                col(UserReportAssociation.id).in_(rows.team_report_ids)
            )
        )


@pytest.fixture
def report(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> ReportWithRuns:
    with owner_sessions.begin() as session:
        economy = store_report(session, catalog)
        other = store_report(session, catalog)
        return ReportWithRuns(
            report_id=economy.report_id,
            run_id=store_report_run(
                session, catalog, economy, RunSettings(VERSIONS)
            ).report_run_id,
            newer_run_id=store_report_run(
                session,
                catalog,
                economy,
                RunSettings(
                    {**VERSIONS, "policyengine_version": "4.3.0"},
                ),
            ).report_run_id,
            other_report_id=other.report_id,
            other_run_id=store_report_run(
                session, catalog, other, RunSettings(VERSIONS)
            ).report_run_id,
        )


@dataclass(frozen=True)
class TeamServer:
    """A client for a server holding the team-report permission, and its token."""

    client: TestClient
    headers: dict[str, str]

    def post(self, path: str, body: dict[str, Any]) -> Response:
        return self.client.post(path, json=body, headers=self.headers)

    def patch(self, path: str, body: dict[str, Any]) -> Response:
        return self.client.patch(path, json=body, headers=self.headers)

    def get(self, path: str) -> Response:
        return self.client.get(path, headers=self.headers)

    def delete(self, path: str) -> Response:
        return self.client.delete(path, headers=self.headers)


@dataclass(frozen=True)
class TeamReportCase:
    """The database, the reports, the service and the clients one test uses."""

    owner_sessions: sessionmaker[Session]
    runtime_sessions: sessionmaker[Session]
    created: CreatedRows
    report: ReportWithRuns
    service: V2UserReportService
    team_server: TeamServer
    # Another server whose token carries the permission.
    other_team_server: TeamServer

    def new_browser(self) -> tuple[TestClient, UUID]:
        """Serve the user-report routes to a new signed-out browser, as its owner."""
        principal = UnauthenticatedPrincipal(user_id=uuid4())
        self.created.browser_user_ids.append(principal.user_id)
        client, _flask_calls = user_route_client(
            require_user=lambda: principal,
            v2_user_report_service_factory=lambda: self.service,
        )
        return client, principal.user_id

    def reader(self) -> TestClient:
        """Serve the routes to anyone holding a link, with no credential."""
        client, _flask_calls = user_route_client(
            require_user=None, v2_user_report_service_factory=lambda: self.service
        )
        return client

    def create_team_report(
        self, body: dict[str, Any], server: TeamServer | None = None
    ) -> dict[str, Any]:
        creating_server = self.team_server if server is None else server
        item = created_item(creating_server.post(f"{TEAM_REPORTS}{COUNTRY}", body))
        self.created.team_report_ids.append(UUID(item["id"]))
        return item

    def stored_row(self, association_id: str) -> dict[str, Any]:
        with self.owner_sessions.begin() as session:
            row = session.get(UserReportAssociation, UUID(association_id))
            assert row is not None
            return row.model_dump()

    def body(self) -> dict[str, Any]:
        """Every field a team report can hold, for one economy report and its run."""
        return as_json(
            {
                "country_id": "us",
                "report_id": self.report.report_id,
                "current_run_id": self.report.run_id,
                "name": "HB 1 as introduced",
                "description": "Scored when the bill was introduced",
                "source_note": "Bill text of 2026-01-12",
                "provisions": [GROWTH_SETTINGS],
                "validation": VALIDATION,
            }
        )


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Return Session factories acting as API v1's runtime role."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


@pytest.fixture
def case(
    monkeypatch: pytest.MonkeyPatch,
    owner_sessions: sessionmaker[Session],
    created: CreatedRows,
    report: ReportWithRuns,
    runtime_sessions: sessionmaker[Session],
) -> TeamReportCase:
    """Serve the routes to a server client whose token has both permissions.

    The server's client uses the real authenticator, so it acts for no user;
    the service's Sessions act as API v1's runtime role.
    """
    configure_credentials(monkeypatch)
    service = V2UserReportService(
        UserReportDatabaseSession(runtime_sessions), default_legacy_references()
    )
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )
    return TeamReportCase(
        owner_sessions=owner_sessions,
        runtime_sessions=runtime_sessions,
        created=created,
        report=report,
        service=service,
        team_server=team_server(client, ALLOWED_CLIENT_ID),
        other_team_server=team_server(client, SECOND_ALLOWED_CLIENT_ID),
    )


def team_server(client: TestClient, client_id: str) -> TeamServer:
    """Send requests as the server ``client_id``, holding both permissions.

    Every server needs the server access permission; a team server also needs
    the team-report permission.
    """
    token = server_token(
        client_id, scope=f"{SERVER_ACCESS_PERMISSION} {TEAM_REPORT_PERMISSION}"
    )
    return TeamServer(client=client, headers={"Authorization": bearer(token)})


def as_json(fields: dict[str, Any]) -> dict[str, Any]:
    return {
        name: str(value) if isinstance(value, UUID) else value
        for name, value in fields.items()
    }


def last_run_at(item: dict[str, Any]) -> datetime:
    """Read an answered association's last_run_at, which must be set."""
    value = item["last_run_at"]
    assert isinstance(value, str), item
    return datetime.fromisoformat(value)


def created_item(response: Response) -> dict[str, Any]:
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def without(fields: dict[str, Any], names: set[str]) -> dict[str, Any]:
    return {name: value for name, value in fields.items() if name not in names}


def api_v1_report_body(case: TeamReportCase) -> dict[str, Any]:
    """Return the case's association body, naming only an API v1 report output."""
    return {
        **case.body(),
        "report_id": None,
        "current_run_id": None,
        "legacy_report_id": API_V1_REPORT_ID,
    }


def shared_item(client: TestClient, association_id: str) -> dict[str, Any]:
    response = client.get(f"{SHARED_REPORTS}/{association_id}{COUNTRY}")
    assert response.status_code == 200, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def test_a_team_report_is_stored_as_a_users_association_is_apart_from_the_user(
    case: TeamReportCase,
) -> None:
    browser, browser_user_id = case.new_browser()

    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    before_save = datetime.now(UTC)
    team_item = case.create_team_report(case.body())
    after_save = datetime.now(UTC)

    users_row = case.stored_row(users_item["id"])
    team_row = case.stored_row(team_item["id"])
    # The browser has requested no run of the report; the team report takes
    # the time it was saved.
    assert users_row["last_run_at"] is None
    assert before_save <= team_row["last_run_at"] <= after_save
    assert (users_row["user_id"], users_row["created_by_client_id"]) == (
        browser_user_id,
        None,
    )
    assert (team_row["user_id"], team_row["created_by_client_id"]) == (
        None,
        ALLOWED_CLIENT_ID,
    )
    assert without(team_row, COLUMNS_THAT_DIFFER) == without(
        users_row, COLUMNS_THAT_DIFFER
    )
    assert team_item["user_id"] is None
    assert without(team_item, COLUMNS_THAT_DIFFER) == without(
        users_item, COLUMNS_THAT_DIFFER
    )


def test_the_team_routes_read_a_team_report_as_the_user_routes_read_a_users_one(
    case: TeamReportCase,
) -> None:
    browser, _browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    team_item = case.create_team_report(case.body())

    users_read = browser.get(f"{USER_REPORTS}/{users_item['id']}{COUNTRY}")
    team_read = case.team_server.get(f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}")

    assert users_read.status_code == 200, users_read.text
    assert team_read.status_code == 200, team_read.text
    team_read_item = team_read.json()["result"]["item"]
    assert team_read_item == team_item
    assert without(team_read_item, COLUMNS_THAT_DIFFER) == without(
        users_read.json()["result"]["item"], COLUMNS_THAT_DIFFER
    )


def test_the_shared_read_answers_a_team_report_as_it_answers_a_users_association(
    case: TeamReportCase,
) -> None:
    browser, _browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    team_item = case.create_team_report(case.body())
    reader = case.reader()

    users_shared = shared_item(reader, users_item["id"])
    team_shared = shared_item(reader, team_item["id"])

    assert team_shared["id"] == team_item["id"]
    assert team_shared["current_run_id"] == str(case.report.run_id)
    assert without(team_shared, SHARED_FIELDS_THAT_DIFFER) == without(
        users_shared, SHARED_FIELDS_THAT_DIFFER
    )


def test_no_users_listing_holds_a_team_report(case: TeamReportCase) -> None:
    browser, _browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    team_item = case.create_team_report(case.body())

    listed = browser.get(f"{USER_REPORTS}{COUNTRY}")

    assert listed.status_code == 200, listed.text
    listed_ids = [item["id"] for item in listed.json()["result"]["items"]]
    assert listed_ids == [users_item["id"]]
    assert team_item["id"] not in listed_ids


def test_the_team_routes_change_and_delete_a_team_report(case: TeamReportCase) -> None:
    team_item = case.create_team_report(case.body())
    team_report_path = f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}"
    report = case.report

    changed = case.team_server.patch(
        team_report_path,
        as_json(
            {
                "name": "HB 1 as amended",
                "report_id": report.other_report_id,
                "current_run_id": report.other_run_id,
            }
        ),
    )
    reader = case.reader()
    after_change = shared_item(reader, team_item["id"])
    deleted = case.team_server.delete(team_report_path)
    after_delete = reader.get(f"{SHARED_REPORTS}/{team_item['id']}{COUNTRY}")

    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["item"]["user_id"] is None
    assert (
        after_change["name"],
        after_change["report_id"],
        after_change["current_run_id"],
    ) == ("HB 1 as amended", str(report.other_report_id), str(report.other_run_id))
    assert deleted.status_code == 204, deleted.text
    assert after_delete.status_code == 404, after_delete.text


def test_a_team_report_moves_to_a_new_run_as_a_users_association_does(
    case: TeamReportCase,
) -> None:
    browser, _browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    team_item = case.create_team_report(case.body())
    new_run = as_json({"current_run_id": case.report.newer_run_id})

    users_moved = browser.patch(
        f"{USER_REPORTS}/{users_item['id']}{COUNTRY}", json=new_run
    )
    team_moved = case.team_server.patch(
        f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}", new_run
    )

    assert users_moved.status_code == 200, users_moved.text
    assert team_moved.status_code == 200, team_moved.text
    assert without(team_moved.json()["result"]["item"], COLUMNS_THAT_DIFFER) == (
        without(users_moved.json()["result"]["item"], COLUMNS_THAT_DIFFER)
    )


def test_a_user_cannot_read_change_or_delete_a_team_report(
    case: TeamReportCase,
) -> None:
    team_item = case.create_team_report(case.body())
    browser, _browser_user_id = case.new_browser()
    users_path = f"{USER_REPORTS}/{team_item['id']}{COUNTRY}"

    read = browser.get(users_path)
    changed = browser.patch(users_path, json={"name": "Taken over"})
    deleted = browser.delete(users_path)

    assert [read.status_code, changed.status_code, deleted.status_code] == [
        404,
        404,
        404,
    ]
    assert shared_item(case.reader(), team_item["id"])["name"] == "HB 1 as introduced"


def test_the_team_routes_cannot_read_change_or_delete_a_users_association(
    case: TeamReportCase,
) -> None:
    browser, _browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    team_path = f"{TEAM_REPORTS}/{users_item['id']}{COUNTRY}"

    read = case.team_server.get(team_path)
    changed = case.team_server.patch(team_path, {"name": "Taken over"})
    deleted = case.team_server.delete(team_path)

    assert [read.status_code, changed.status_code, deleted.status_code] == [
        404,
        404,
        404,
    ]
    kept = browser.get(f"{USER_REPORTS}/{users_item['id']}{COUNTRY}")
    assert kept.status_code == 200, kept.text
    assert kept.json()["result"]["item"]["name"] == "HB 1 as introduced"


def test_only_the_server_that_created_a_team_report_reads_changes_or_deletes_it(
    case: TeamReportCase,
) -> None:
    """Another server holding the permission finds no team report it didn't create.

    As a user finds no other user's association, the server gets 404.
    """
    team_item = case.create_team_report(case.body())
    others_item = case.create_team_report(case.body(), case.other_team_server)
    team_path = f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}"

    read = case.other_team_server.get(team_path)
    changed = case.other_team_server.patch(team_path, {"name": "Taken over"})
    deleted = case.other_team_server.delete(team_path)
    own_change = case.other_team_server.patch(
        f"{TEAM_REPORTS}/{others_item['id']}{COUNTRY}", {"name": "Renamed"}
    )

    assert [read.status_code, changed.status_code, deleted.status_code] == [
        404,
        404,
        404,
    ]
    assert own_change.status_code == 200, own_change.text
    team_row = case.stored_row(team_item["id"])
    assert (team_row["name"], team_row["created_by_client_id"]) == (
        "HB 1 as introduced",
        ALLOWED_CLIENT_ID,
    )
    assert case.stored_row(others_item["id"])["created_by_client_id"] == (
        SECOND_ALLOWED_CLIENT_ID
    )


def test_a_team_report_links_to_no_user_policy_association(
    case: TeamReportCase,
) -> None:
    """A team report has no user, so no user's policy association is its to link."""
    browser, browser_user_id = case.new_browser()
    # Saving an association provisions the browser's user, which then owns a
    # user-policy association a user-report association of its own may link.
    created_item(browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    with case.owner_sessions.begin() as session:
        policy_association = UserPolicy(
            user_id=browser_user_id, country_id="us", legacy_policy_id=1
        )
        session.add(policy_association)
        session.flush()
        user_policy_id = str(policy_association.id)
    users_link = browser.post(
        f"{USER_REPORTS}{COUNTRY}",
        json={**case.body(), "user_policy_id": user_policy_id},
    )
    team_item = case.create_team_report(case.body())
    link_fields = ("user_policy_id", "baseline_user_policy_id")

    responses = [
        case.team_server.post(
            f"{TEAM_REPORTS}{COUNTRY}", {**case.body(), link_field: user_policy_id}
        )
        for link_field in link_fields
    ] + [
        case.team_server.patch(
            f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}", {link_field: user_policy_id}
        )
        for link_field in link_fields
    ]

    assert users_link.status_code == 201, users_link.text
    assert [response.status_code for response in responses] == [400] * 4, [
        response.text for response in responses
    ]
    assert {response.json()["message"] for response in responses} == {
        "A team report can't link to user-policy associations"
    }
    row = case.stored_row(team_item["id"])
    assert (row["user_policy_id"], row["baseline_user_policy_id"]) == (None, None)


def test_a_team_reports_last_run_at_is_when_it_was_saved_or_repointed(
    case: TeamReportCase,
) -> None:
    """API v1's clock sets it, whatever the server sends.

    A save sets it, and so does a change of the report or its current run; a
    change of anything else, or a run it already shows, leaves it.
    """
    report = case.report
    sent_time = "2020-01-01T00:00:00Z"
    before_save = datetime.now(UTC)
    team_item = case.create_team_report({**case.body(), "last_run_at": sent_time})
    saved_at = last_run_at(team_item)
    team_path = f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}"

    renamed = case.team_server.patch(
        team_path, {"name": "HB 1 as amended", "last_run_at": sent_time}
    )
    same_run = case.team_server.patch(
        team_path, as_json({"current_run_id": report.run_id})
    )
    before_new_run = datetime.now(UTC)
    new_run = case.team_server.patch(
        team_path, as_json({"current_run_id": report.newer_run_id})
    )
    before_new_report = datetime.now(UTC)
    new_report = case.team_server.patch(
        team_path,
        as_json(
            {"report_id": report.other_report_id, "current_run_id": report.other_run_id}
        ),
    )
    after_new_report = datetime.now(UTC)

    assert before_save <= saved_at <= before_new_run
    for unchanged in (renamed, same_run):
        assert unchanged.status_code == 200, unchanged.text
        assert last_run_at(unchanged.json()["result"]["item"]) == saved_at
    assert new_run.status_code == 200, new_run.text
    assert new_report.status_code == 200, new_report.text
    new_run_at = last_run_at(new_run.json()["result"]["item"])
    new_report_at = last_run_at(new_report.json()["result"]["item"])
    assert before_new_run <= new_run_at <= before_new_report
    assert before_new_report <= new_report_at <= after_new_report


def test_a_team_reports_last_run_at_follows_its_budget_window_run(
    case: TeamReportCase, catalog: CatalogRows
) -> None:
    """A new current run of a budget-window report sets it, as a report's does."""
    with case.owner_sessions.begin() as session:
        window_report = store_report(session, catalog, budget_window_size=2)
        failed_run_id = store_budget_window_run(
            session,
            catalog,
            window_report,
            RunSettings(VERSIONS, status="failed", error_message="A year failed"),
        )
        succeeded_run_id = store_budget_window_run(
            session, catalog, window_report, RunSettings(VERSIONS)
        )
    team_item = case.create_team_report(
        as_json(
            {
                **case.body(),
                "report_id": window_report.report_id,
                "budget_window_years": 2,
                "current_run_id": failed_run_id,
            }
        )
    )
    saved_at = last_run_at(team_item)

    before_new_run = datetime.now(UTC)
    new_run = case.team_server.patch(
        f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}",
        as_json({"current_run_id": succeeded_run_id}),
    )
    after_new_run = datetime.now(UTC)

    assert new_run.status_code == 200, new_run.text
    row = case.stored_row(team_item["id"])
    assert row["current_budget_window_run_id"] == succeeded_run_id
    new_run_at = last_run_at(new_run.json()["result"]["item"])
    assert saved_at <= before_new_run <= new_run_at <= after_new_run


def test_no_household_link_joins_a_team_report(
    case: TeamReportCase, catalog: CatalogRows
) -> None:
    """The database refuses a link of a user-household association to a team report.

    A ``user_report_user_households`` row's user is required, and its key
    names the user-report association together with that user, which a team
    report doesn't have. PostgreSQL checks that key when the transaction
    commits.
    """
    browser, browser_user_id = case.new_browser()
    # Saving an association provisions the browser's user, which can then own
    # a user-household association.
    created_item(browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    team_item = case.create_team_report(case.body())
    household_id, user_household_id = uuid4(), uuid4()
    with case.owner_sessions.begin() as session:
        add_row(
            session,
            Household,
            id=household_id,
            country_id="us",
            household_data={},
            canonicalization_version=1,
            content_hash=uuid4().hex * 2,
        )
        catalog.household_ids.append(household_id)
        household_report = store_report(session, catalog, household_id=household_id)
        household_run_id = store_report_run(
            session, catalog, household_report, RunSettings(VERSIONS)
        ).report_run_id
        add_row(
            session,
            UserHouseholdAssociation,
            id=user_household_id,
            user_id=browser_user_id,
            country_id="us",
            household_id=household_id,
        )
    link = {
        "user_report_id": UUID(team_item["id"]),
        "user_household_id": user_household_id,
        "country_id": "us",
        "year": 2026,
        "report_id": household_report.report_id,
        "current_report_run_id": household_run_id,
    }

    with case.owner_sessions() as session:
        with refused(session, match="user_id"):
            add_row(session, UserReportUserHousehold, user_id=None, **link)
        add_row(session, UserReportUserHousehold, user_id=browser_user_id, **link)
        with pytest.raises(
            IntegrityError, match="fk_user_report_user_households_user_report"
        ):
            session.commit()


def test_a_team_report_may_name_an_api_v1_report(case: TeamReportCase) -> None:
    """A team report names an API v1 report output as a user's association does.

    The state-legislative tracker scores bills through API v1, so each bill's
    report is an API v1 report number. Both routes check the number in
    API v1 the same way, and answer one API v1 doesn't hold the same way.
    """
    browser, _ = case.new_browser()
    api_v1_body = api_v1_report_body(case)

    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=api_v1_body)
    )
    team_item = case.create_team_report(api_v1_body)
    reader = case.reader()
    users_shared = shared_item(reader, users_item["id"])
    team_shared = shared_item(reader, team_item["id"])
    unknown_number = {"legacy_report_id": UNKNOWN_API_V1_REPORT_ID}
    users_refusal = browser.patch(
        f"{USER_REPORTS}/{users_item['id']}{COUNTRY}", json=unknown_number
    )
    team_refusal = case.team_server.patch(
        f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}", unknown_number
    )

    users_row = case.stored_row(users_item["id"])
    team_row = case.stored_row(team_item["id"])
    assert (team_row["report_id"], team_row["legacy_report_id"]) == (
        None,
        API_V1_REPORT_ID,
    )
    assert (team_row["user_id"], team_row["created_by_client_id"]) == (
        None,
        ALLOWED_CLIENT_ID,
    )
    assert without(team_row, COLUMNS_THAT_DIFFER) == without(
        users_row, COLUMNS_THAT_DIFFER
    )
    assert without(team_item, COLUMNS_THAT_DIFFER) == without(
        users_item, COLUMNS_THAT_DIFFER
    )
    assert without(team_shared, SHARED_FIELDS_THAT_DIFFER) == without(
        users_shared, SHARED_FIELDS_THAT_DIFFER
    )
    assert users_refusal.status_code == 422, users_refusal.text
    assert team_refusal.status_code == users_refusal.status_code, team_refusal.text
    assert team_refusal.json()["message"] == users_refusal.json()["message"]
    assert case.stored_row(team_item["id"])["legacy_report_id"] == API_V1_REPORT_ID


def test_a_team_reports_last_run_at_follows_its_api_v1_report(
    case: TeamReportCase,
) -> None:
    """A save naming an API v1 report output sets it, and so does a new number.

    API v1's clock sets it, whatever the server sends; a change that names
    the same API v1 report output again leaves it.
    """
    sent_time = "2020-01-01T00:00:00Z"
    before_save = datetime.now(UTC)
    team_item = case.create_team_report(
        {**api_v1_report_body(case), "last_run_at": sent_time}
    )
    after_save = datetime.now(UTC)
    team_path = f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}"

    before_new_number = datetime.now(UTC)
    new_number = case.team_server.patch(
        team_path,
        {"legacy_report_id": OTHER_API_V1_REPORT_ID, "last_run_at": sent_time},
    )
    after_new_number = datetime.now(UTC)
    same_number = case.team_server.patch(
        team_path,
        {"legacy_report_id": OTHER_API_V1_REPORT_ID, "last_run_at": sent_time},
    )

    saved_at = last_run_at(team_item)
    assert before_save <= saved_at <= after_save
    assert new_number.status_code == 200, new_number.text
    assert same_number.status_code == 200, same_number.text
    new_number_item = new_number.json()["result"]["item"]
    assert new_number_item["legacy_report_id"] == OTHER_API_V1_REPORT_ID
    new_number_at = last_run_at(new_number_item)
    assert before_new_number <= new_number_at <= after_new_number
    assert last_run_at(same_number.json()["result"]["item"]) == new_number_at


def test_a_users_association_naming_an_api_v1_report_keeps_the_last_run_at_sent(
    case: TeamReportCase,
) -> None:
    """Only a team report's last_run_at is API v1's; a user's is the one sent.

    No user requests runs of an API v1 report output through API v2, so a
    user's association naming one keeps the time the caller sends, on a save
    and on a change of its number, and keeps the stored time when a change
    sends none.
    """
    browser, _ = case.new_browser()
    saved_time = "2020-01-01T00:00:00+00:00"
    changed_time = "2021-06-01T12:00:00+00:00"

    users_item = created_item(
        browser.post(
            f"{USER_REPORTS}{COUNTRY}",
            json={**api_v1_report_body(case), "last_run_at": saved_time},
        )
    )
    changed = browser.patch(
        f"{USER_REPORTS}/{users_item['id']}{COUNTRY}",
        json={"legacy_report_id": OTHER_API_V1_REPORT_ID, "last_run_at": changed_time},
    )
    changed_without_time = browser.patch(
        f"{USER_REPORTS}/{users_item['id']}{COUNTRY}",
        json={"legacy_report_id": API_V1_REPORT_ID},
    )

    assert last_run_at(users_item) == datetime.fromisoformat(saved_time)
    for response in (changed, changed_without_time):
        assert response.status_code == 200, response.text
        assert last_run_at(response.json()["result"]["item"]) == (
            datetime.fromisoformat(changed_time)
        )


def test_the_move_of_api_v1_report_outputs_moves_a_team_report(
    case: TeamReportCase,
) -> None:
    """The move selects a team report naming only an API v1 report output.

    It reads no user for a saved report: it gives the row the API v2 report
    of its API v1 report output, which a team report takes as a user's
    association does. A run kept to some users still selects only theirs.
    """
    browser, browser_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=api_v1_report_body(case))
    )
    team_item = case.create_team_report(api_v1_report_body(case))
    team_report_id = UUID(team_item["id"])
    read_pending = (
        saved_record_migration_reads.read_saved_reports_holding_only_v1_reports
    )

    with case.runtime_sessions() as session:
        every_pending = {
            row.id: pending_saved_report(row)
            for row in read_pending(
                session, country_ids=["us"], user_ids=None, limit=None
            )
        }
        users_pending = {
            row.id
            for row in read_pending(
                session, country_ids=["us"], user_ids=[browser_user_id], limit=None
            )
        }
    with case.runtime_sessions.begin() as session:
        pointed = saved_record_migration_updates.set_saved_report_report(
            session,
            row_id=team_report_id,
            legacy_report_id=API_V1_REPORT_ID,
            report_id=case.report.report_id,
        )

    assert {UUID(users_item["id"]), team_report_id} <= every_pending.keys()
    team_record = every_pending[team_report_id]
    assert (team_record.user_id, team_record.legacy_id) == (None, API_V1_REPORT_ID)
    assert users_pending == {UUID(users_item["id"])}
    assert pointed
    moved = case.team_server.get(f"{TEAM_REPORTS}/{team_report_id}{COUNTRY}")
    assert moved.status_code == 200, moved.text
    moved_item = moved.json()["result"]["item"]
    assert (moved_item["report_id"], moved_item["legacy_report_id"]) == (
        str(case.report.report_id),
        API_V1_REPORT_ID,
    )


def test_a_moved_association_takes_another_report_as_a_team_or_a_users_does(
    case: TeamReportCase,
) -> None:
    """Naming another API v2 report replaces both references the move left.

    The move of API v1 report outputs keeps an association's API v1 report
    number and adds the API v2 report made of it. An update naming another
    API v2 report clears the number, which no longer describes the report,
    so a re-scored bill keeps its team report and link. Naming the same
    report keeps both; naming another API v1 report number is still refused,
    since the API v2 report stays. A user's association is treated the same.
    """
    report = case.report
    browser, _ = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=api_v1_report_body(case))
    )
    team_item = case.create_team_report(api_v1_report_body(case))
    with case.runtime_sessions.begin() as session:
        for association_id in (users_item["id"], team_item["id"]):
            assert saved_record_migration_updates.set_saved_report_report(
                session,
                row_id=UUID(association_id),
                legacy_report_id=API_V1_REPORT_ID,
                report_id=report.report_id,
            )
    users_path = f"{USER_REPORTS}/{users_item['id']}{COUNTRY}"
    team_path = f"{TEAM_REPORTS}/{team_item['id']}{COUNTRY}"
    moved_report = as_json({"report_id": report.report_id})
    new_number = {"legacy_report_id": OTHER_API_V1_REPORT_ID}
    other_report = as_json(
        {"report_id": report.other_report_id, "current_run_id": report.other_run_id}
    )

    responses = {
        name: (
            browser.patch(users_path, json=body),
            case.team_server.patch(team_path, body),
        )
        for name, body in (
            ("moved_report", moved_report),
            ("new_number", new_number),
            ("other_report", other_report),
        )
    }

    for users_response, team_response in (
        responses["moved_report"],
        responses["other_report"],
    ):
        assert users_response.status_code == 200, users_response.text
        assert team_response.status_code == 200, team_response.text
    users_refusal, team_refusal = responses["new_number"]
    assert users_refusal.status_code == 400, users_refusal.text
    assert team_refusal.status_code == 400, team_refusal.text
    assert team_refusal.json()["message"] == users_refusal.json()["message"]
    for kept_response in responses["moved_report"]:
        kept = kept_response.json()["result"]["item"]
        assert (kept["report_id"], kept["legacy_report_id"]) == (
            str(report.report_id),
            API_V1_REPORT_ID,
        )
    users_row = case.stored_row(users_item["id"])
    team_row = case.stored_row(team_item["id"])
    assert (
        team_row["report_id"],
        team_row["legacy_report_id"],
        team_row["current_report_run_id"],
    ) == (report.other_report_id, None, report.other_run_id)
    assert without(team_row, COLUMNS_THAT_DIFFER) == without(
        users_row, COLUMNS_THAT_DIFFER
    )


def test_moving_a_users_associations_moves_no_team_report(
    case: TeamReportCase,
) -> None:
    """Signing in moves a browser's associations by user ID, never a team report's."""
    browser, browser_user_id = case.new_browser()
    target, target_user_id = case.new_browser()
    users_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    created_item(target.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    team_item = case.create_team_report(case.body())

    with case.runtime_sessions.begin() as session:
        reassign_user_associations(
            session, from_user_id=browser_user_id, to_user_id=target_user_id
        )

    assert case.stored_row(users_item["id"])["user_id"] == target_user_id
    assert case.stored_row(team_item["id"])["user_id"] is None

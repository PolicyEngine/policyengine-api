"""Which user-report associations' runs change only when their owner chooses.

On app v3's API v2 routes, a standard user's out-of-date report re-runs by
itself and each finished run becomes the user-report association's current
run. An author's or admin's association, a team report, and any copy
of one of those don't: their owner re-runs them and chooses the run their link
shows (D8 · 6). Reads of a user-report association say which with
``owner_chooses_run``, set when the association is created and never changed
after: true when its creator is then an author or admin, for a team report,
and for a copy whose source is true. ``POST /v2/user-reports`` takes the
user-report association a copy is made from (``copied_from_user_report_id``),
which must be in the same country and name the same report; the owner's reads
show it, the shared read doesn't, and it becomes null when the source is
deleted.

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
from alembic.config import Config
from sqlalchemy import delete, update
from sqlmodel import col

from policyengine_api.constants import REPO
from policyengine_api.data.v2.models import User, UserReportAssociation
from policyengine_api.services.v2.identity.types import UnauthenticatedPrincipal
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from tests.integration.stored_report_rows import (
    RunSettings,
    delete_catalog,
    store_catalog,
    store_report,
    store_report_run,
)
from tests.integration.user_report_run_support import store_signed_in_user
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

VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}
USER_REPORTS = "/v2/user-reports"
TEAM_REPORTS = "/v2/team-reports"
SHARED_REPORTS = "/v2/shared-reports"
COUNTRY = "?country_id=us"
TEAM_REPORT_PERMISSION = "team_reports:write"
# An API v1 report output that default_legacy_references says exists in the US.
API_V1_REPORT_ID = 615
COPY_SOURCE_REPORT_MESSAGE = (
    "A copy names the same report as the user-report association it is copied from"
)


@dataclass(frozen=True)
class TwoReports:
    """An economy report with a run, and another report with a run."""

    report_id: UUID
    run_id: UUID
    other_report_id: UUID
    other_run_id: UUID


@dataclass(frozen=True)
class CreatedRows:
    """Users and team reports a test creates, deleted before the catalog."""

    user_ids: list[UUID] = field(default_factory=list)
    team_report_ids: list[UUID] = field(default_factory=list)


@pytest.fixture
def owner_sessions(v2_owner_sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the database owner's Session factories, its schema migrated to head."""
    command.upgrade(Config(str(REPO / "alembic-v2.ini")), "head")
    return v2_owner_sessions


@pytest.fixture
def runtime_sessions(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> sessionmaker[Session]:
    """Return Session factories acting as API v1's runtime role."""
    return v2_sessions_as_role(managed_v2_roles.runtime)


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
        session.execute(delete(User).where(col(User.id).in_(rows.user_ids)))
        session.execute(
            delete(UserReportAssociation).where(
                col(UserReportAssociation.id).in_(rows.team_report_ids)
            )
        )


@pytest.fixture
def reports(owner_sessions: sessionmaker[Session], catalog: CatalogRows) -> TwoReports:
    with owner_sessions.begin() as session:
        economy = store_report(session, catalog)
        other = store_report(session, catalog)
        return TwoReports(
            report_id=economy.report_id,
            run_id=store_report_run(
                session, catalog, economy, RunSettings(VERSIONS)
            ).report_run_id,
            other_report_id=other.report_id,
            other_run_id=store_report_run(
                session, catalog, other, RunSettings(VERSIONS)
            ).report_run_id,
        )


@dataclass(frozen=True)
class RunChoiceCase:
    """The database, the reports, the service and the clients one test uses."""

    owner_sessions: sessionmaker[Session]
    runtime_sessions: sessionmaker[Session]
    created: CreatedRows
    reports: TwoReports
    service: V2UserReportService
    team_client: TestClient
    team_headers: dict[str, str]

    def owner_client(self, kind: str) -> TestClient:
        """Serve the user-report routes to a new owner of ``kind``.

        ``kind`` is ``browser`` (a signed-out browser) or a signed-in user's
        type: ``standard``, ``author`` or ``admin``.
        """
        if kind == "browser":
            browser = UnauthenticatedPrincipal(user_id=uuid4())
            self.created.user_ids.append(browser.user_id)
            return self.client_for(browser)
        principal, user_id = store_signed_in_user(
            self.runtime_sessions, self.owner_sessions, user_type=kind
        )
        self.created.user_ids.append(user_id)
        return self.client_for(principal)

    def client_for(self, principal: AccountPrincipal) -> TestClient:
        """Serve the user-report routes to ``principal`` as the owner."""
        client, _flask_calls = user_route_client(
            require_user=lambda: principal,
            v2_user_report_service_factory=lambda: self.service,
        )
        return client

    def reader(self) -> TestClient:
        """Serve the routes to anyone holding a link, with no credential."""
        client, _flask_calls = user_route_client(
            require_user=None, v2_user_report_service_factory=lambda: self.service
        )
        return client

    def create_team_report(self, body: dict[str, Any]) -> dict[str, Any]:
        item = created_item(
            self.team_client.post(
                f"{TEAM_REPORTS}{COUNTRY}", json=body, headers=self.team_headers
            )
        )
        self.created.team_report_ids.append(UUID(item["id"]))
        return item

    def read_team_report(self, association_id: str) -> dict[str, Any]:
        return read_item(
            self.team_client.get(
                f"{TEAM_REPORTS}/{association_id}{COUNTRY}", headers=self.team_headers
            )
        )

    def body(self, **fields: Any) -> dict[str, Any]:
        """Return the body of a user-report association naming the report at its run."""
        return as_json(
            {
                "country_id": "us",
                "report_id": self.reports.report_id,
                "current_run_id": self.reports.run_id,
                "name": "HB 1 as introduced",
                **fields,
            }
        )

    def set_user_type(self, user_id: UUID, user_type: str) -> None:
        with self.owner_sessions.begin() as session:
            session.execute(
                update(User).where(col(User.id) == user_id).values(user_type=user_type)
            )


@pytest.fixture
def case(
    monkeypatch: pytest.MonkeyPatch,
    owner_sessions: sessionmaker[Session],
    runtime_sessions: sessionmaker[Session],
    created: CreatedRows,
    reports: TwoReports,
) -> RunChoiceCase:
    """Serve the routes, with the service's Sessions acting as the runtime role."""
    configure_credentials(monkeypatch)
    service = V2UserReportService(
        UserReportDatabaseSession(runtime_sessions), default_legacy_references()
    )
    team_client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )
    # Every server needs the server access permission; a team server also
    # needs the team-report permission.
    token = server_token(
        ALLOWED_CLIENT_ID, scope=f"{SERVER_ACCESS_PERMISSION} {TEAM_REPORT_PERMISSION}"
    )
    return RunChoiceCase(
        owner_sessions=owner_sessions,
        runtime_sessions=runtime_sessions,
        created=created,
        reports=reports,
        service=service,
        team_client=team_client,
        team_headers={"Authorization": bearer(token)},
    )


def as_json(fields: dict[str, Any]) -> dict[str, Any]:
    return {
        name: str(value) if isinstance(value, UUID) else value
        for name, value in fields.items()
    }


def created_item(response: Response) -> dict[str, Any]:
    assert response.status_code == 201, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def read_item(response: Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    item: dict[str, Any] = response.json()["result"]["item"]
    return item


def owner_reads(client: TestClient, association_id: str) -> list[dict[str, Any]]:
    """Return the owner's read of the association and its item in the listing."""
    listed = read_items(client.get(f"{USER_REPORTS}{COUNTRY}"))
    return [
        read_item(client.get(f"{USER_REPORTS}/{association_id}{COUNTRY}")),
        *[item for item in listed if item["id"] == association_id],
    ]


def read_items(response: Response) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["result"]["items"]
    return items


def shared_item(case: RunChoiceCase, association_id: str) -> dict[str, Any]:
    return read_item(case.reader().get(f"{SHARED_REPORTS}/{association_id}{COUNTRY}"))


def run_choice(item: dict[str, Any]) -> tuple[Any, Any]:
    """Return an owner's read's flag and the source it was copied from."""
    return item.get("owner_chooses_run"), item.get("copied_from_user_report_id")


@pytest.mark.parametrize(
    ("kind", "owner_chooses_run"),
    [("browser", False), ("standard", False), ("author", True), ("admin", True)],
)
def test_each_read_says_whether_the_owner_chooses_the_run(
    case: RunChoiceCase, kind: str, *, owner_chooses_run: bool
) -> None:
    """An author's or admin's association is flagged; a standard user's isn't."""
    owner = case.owner_client(kind)

    item = created_item(owner.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))

    reads = owner_reads(owner, item["id"])
    assert len(reads) == 2
    assert [run_choice(read) for read in [item, *reads]] == [
        (owner_chooses_run, None)
    ] * 3
    shared = shared_item(case, item["id"])
    assert shared.get("owner_chooses_run") is owner_chooses_run
    assert "copied_from_user_report_id" not in shared


def test_a_team_report_is_flagged(case: RunChoiceCase) -> None:
    """A team report's runs change only when its server chooses, from any source."""
    browser = case.owner_client("browser")
    browsers_item = created_item(
        browser.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )

    team_item = case.create_team_report(case.body())
    team_copy = case.create_team_report(
        case.body(copied_from_user_report_id=browsers_item["id"])
    )

    assert run_choice(team_item) == (True, None)
    assert run_choice(case.read_team_report(team_item["id"])) == (True, None)
    assert shared_item(case, team_item["id"]).get("owner_chooses_run") is True
    assert run_choice(case.read_team_report(team_copy["id"])) == (
        True,
        browsers_item["id"],
    )


@pytest.mark.parametrize(
    ("source_kind", "owner_chooses_run"),
    [("browser", False), ("standard", False), ("author", True), ("admin", True)],
)
def test_a_readers_copy_takes_its_sources_flag(
    case: RunChoiceCase, source_kind: str, *, owner_chooses_run: bool
) -> None:
    """A reader's copy follows the source it names; only its owner sees the source."""
    source_owner = case.owner_client(source_kind)
    source = created_item(
        source_owner.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    reader = case.owner_client("browser")

    copy = created_item(
        reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=source["id"]),
        )
    )

    assert [run_choice(read) for read in [copy, *owner_reads(reader, copy["id"])]] == [
        (owner_chooses_run, source["id"])
    ] * 3
    shared = shared_item(case, copy["id"])
    assert shared.get("owner_chooses_run") is owner_chooses_run
    assert "copied_from_user_report_id" not in shared


def test_a_copy_hides_its_households_when_its_source_shows_them(
    case: RunChoiceCase,
) -> None:
    """A copy takes ``owner_chooses_run`` from its source, not ``show_households``."""
    author = case.owner_client("author")
    source = created_item(author.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    shown = author.patch(
        f"{USER_REPORTS}/{source['id']}{COUNTRY}", json={"show_households": True}
    )
    assert read_item(shown)["show_households"] is True
    reader = case.owner_client("browser")

    copy = created_item(
        reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=source["id"]),
        )
    )

    assert [
        (read["owner_chooses_run"], read["show_households"])
        for read in [copy, *owner_reads(reader, copy["id"])]
    ] == [(True, False)] * 3
    assert [read["show_households"] for read in owner_reads(author, source["id"])] == [
        True
    ] * 2


def test_a_copy_of_a_team_report_or_of_a_copy_follows_its_source(
    case: RunChoiceCase,
) -> None:
    team_item = case.create_team_report(case.body())
    first_reader = case.owner_client("standard")
    second_reader = case.owner_client("browser")

    first_copy = created_item(
        first_reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=team_item["id"]),
        )
    )
    second_copy = created_item(
        second_reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=first_copy["id"]),
        )
    )

    assert run_choice(first_copy) == (True, team_item["id"])
    assert run_choice(second_copy) == (True, first_copy["id"])


def test_an_admins_copy_of_a_standard_users_report_is_flagged(
    case: RunChoiceCase,
) -> None:
    """The creator's type flags the copy, whatever its source's flag."""
    standard_owner = case.owner_client("standard")
    source = created_item(
        standard_owner.post(f"{USER_REPORTS}{COUNTRY}", json=case.body())
    )
    admin = case.owner_client("admin")

    copy = created_item(
        admin.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=source["id"]),
        )
    )

    assert run_choice(source) == (False, None)
    assert run_choice(copy) == (True, source["id"])


def test_a_copy_names_its_sources_report_and_an_existing_source(
    case: RunChoiceCase,
) -> None:
    """A copy naming another report, or a source the country lacks, is refused.

    A source naming an API v1 report output is copied by naming the same
    number.
    """
    admin = case.owner_client("admin")
    source = created_item(admin.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    api_v1_source = created_item(
        admin.post(
            f"{USER_REPORTS}{COUNTRY}",
            json={"country_id": "us", "legacy_report_id": API_V1_REPORT_ID},
        )
    )
    reader = case.owner_client("browser")
    missing_source_id = str(uuid4())

    other_report = reader.post(
        f"{USER_REPORTS}{COUNTRY}",
        json=case.body(
            report_id=str(case.reports.other_report_id),
            current_run_id=str(case.reports.other_run_id),
            copied_from_user_report_id=source["id"],
        ),
    )
    api_v2_copy_of_api_v1_source = reader.post(
        f"{USER_REPORTS}{COUNTRY}",
        json=case.body(copied_from_user_report_id=api_v1_source["id"]),
    )
    missing_source = reader.post(
        f"{USER_REPORTS}{COUNTRY}",
        json=case.body(copied_from_user_report_id=missing_source_id),
    )
    api_v1_copy = reader.post(
        f"{USER_REPORTS}{COUNTRY}",
        json={
            "country_id": "us",
            "legacy_report_id": API_V1_REPORT_ID,
            "copied_from_user_report_id": api_v1_source["id"],
        },
    )

    for refused in (other_report, api_v2_copy_of_api_v1_source):
        assert refused.status_code == 400, refused.text
        assert refused.json()["message"] == COPY_SOURCE_REPORT_MESSAGE
    assert missing_source.status_code == 422, missing_source.text
    assert missing_source.json()["message"] == (
        f"User-report association {missing_source_id} was not found in country 'us'"
    )
    assert run_choice(created_item(api_v1_copy)) == (True, api_v1_source["id"])
    assert len(read_items(reader.get(f"{USER_REPORTS}{COUNTRY}"))) == 1


def test_a_moved_source_is_copied_by_either_of_its_reports(
    case: RunChoiceCase,
) -> None:
    """A source the move of API v1 report outputs repointed names both reports.

    The move keeps the API v1 report number beside the API v2 report it moved
    the output to, so a copy naming either matches the source.
    """
    admin = case.owner_client("admin")
    source = created_item(admin.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    with case.owner_sessions.begin() as session:
        session.execute(
            update(UserReportAssociation)
            .where(col(UserReportAssociation.id) == UUID(source["id"]))
            .values(legacy_report_id=API_V1_REPORT_ID)
        )
    reader = case.owner_client("browser")

    copies = [
        reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=source["id"]),
        ),
        reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json={
                "country_id": "us",
                "legacy_report_id": API_V1_REPORT_ID,
                "copied_from_user_report_id": source["id"],
            },
        ),
    ]

    assert [run_choice(created_item(copy)) for copy in copies] == [
        (True, source["id"])
    ] * 2


def test_deleting_the_source_keeps_the_copys_flag(case: RunChoiceCase) -> None:
    admin = case.owner_client("admin")
    source = created_item(admin.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    reader = case.owner_client("browser")
    copy = created_item(
        reader.post(
            f"{USER_REPORTS}{COUNTRY}",
            json=case.body(copied_from_user_report_id=source["id"]),
        )
    )

    deleted = admin.delete(f"{USER_REPORTS}/{source['id']}{COUNTRY}")

    assert deleted.status_code == 204, deleted.text
    assert [run_choice(read) for read in owner_reads(reader, copy["id"])] == [
        (True, None)
    ] * 2


def test_an_update_changes_neither_the_flag_nor_the_source(
    case: RunChoiceCase,
) -> None:
    admin = case.owner_client("admin")
    source = created_item(admin.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    item_path = f"{USER_REPORTS}/{source['id']}{COUNTRY}"

    responses = [
        admin.patch(item_path, json={"owner_chooses_run": False}),
        admin.patch(item_path, json={"copied_from_user_report_id": str(uuid4())}),
    ]

    assert [response.status_code for response in responses] == [422, 422], [
        response.text for response in responses
    ]
    assert run_choice(read_item(admin.get(item_path))) == (True, None)


def test_a_users_later_type_change_leaves_their_associations(
    case: RunChoiceCase,
) -> None:
    """The flag is the creator's type when the association was created."""
    principal, user_id = store_signed_in_user(
        case.runtime_sessions, case.owner_sessions, user_type="admin"
    )
    case.created.user_ids.append(user_id)
    owner = case.client_for(principal)
    as_admin = created_item(owner.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))

    case.set_user_type(user_id, "standard")
    as_standard = created_item(owner.post(f"{USER_REPORTS}{COUNTRY}", json=case.body()))
    case.set_user_type(user_id, "author")

    assert [
        read_item(owner.get(f"{USER_REPORTS}/{item['id']}{COUNTRY}")).get(
            "owner_chooses_run"
        )
        for item in (as_admin, as_standard)
    ] == [True, False]

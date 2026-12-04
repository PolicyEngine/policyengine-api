"""A saved report stores which run of its report is current, on migrated PostgreSQL.

A report page's link holds the saved report's ID, and the page shows the run
the saved report stores as current (``current_run_id``): a report run of an
economy or household report, or the budget-window run of a budget window,
the same IDs ``GET /v2/reports/{id}?run_id=`` takes. The owner sets it when
saving the report and with ``PATCH``, which refuses a run that isn't one of
the named report's own; naming another report clears it unless the same
request gives one of that report's runs. The user-report reads and the
shared read answer it. The routes run as API v1's runtime role.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete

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
from tests.integration.user_report_run_support import store_window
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
    from tests.integration.user_report_run_support import StoredWindow

VERSIONS = {"country_package_version": "1.5.0", "policyengine_version": "4.2.0"}
NEWER_VERSIONS = {**VERSIONS, "policyengine_version": "4.3.0"}
SAVED_REPORTS = "/v2/user-reports"
COUNTRY = "?country_id=us"


@dataclass(frozen=True)
class ReportsWithRuns:
    """An economy report with two runs, another report with one, and a window.

    The window is a two-year budget window with one budget-window run, and a
    report run for each year of it.
    """

    economy_id: UUID
    economy_run_id: UUID
    newer_economy_run_id: UUID
    other_id: UUID
    other_run_id: UUID
    window_id: UUID
    window_run_id: UUID
    window_year_run_id: UUID


@pytest.fixture
def owner_sessions(v2_owner_sessions: sessionmaker[Session]) -> sessionmaker[Session]:
    """Return the database owner's Session factories, its schema migrated to head."""
    command.upgrade(Config(str(REPO / "alembic-v2.ini")), "head")
    return v2_owner_sessions


@pytest.fixture
def browsers(owner_sessions: sessionmaker[Session]) -> Iterator[list[UUID]]:
    """Signed-out browsers' user IDs; their users and saved reports go afterwards."""
    user_ids: list[UUID] = []
    yield user_ids
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.fixture
def catalog(
    owner_sessions: sessionmaker[Session], browsers: list[UUID]
) -> Iterator[CatalogRows]:
    """Store a US catalog; delete it after the saved reports that name its reports."""
    with owner_sessions.begin() as session:
        stored = store_catalog(session, "us")
    yield stored
    with owner_sessions.begin() as session:
        session.execute(delete(User).where(User.id.in_(browsers)))
        delete_catalog(session, stored)


@pytest.fixture
def reports(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> ReportsWithRuns:
    with owner_sessions.begin() as session:
        economy = store_report(session, catalog)
        other = store_report(session, catalog)
        window = store_window(
            session, catalog, years=(2026, 2027), settings=RunSettings(VERSIONS)
        )
        return ReportsWithRuns(
            economy_id=economy.report_id,
            economy_run_id=store_report_run(
                session, catalog, economy, RunSettings(VERSIONS)
            ).report_run_id,
            newer_economy_run_id=store_report_run(
                session, catalog, economy, RunSettings(NEWER_VERSIONS)
            ).report_run_id,
            other_id=other.report_id,
            other_run_id=store_report_run(
                session, catalog, other, RunSettings(VERSIONS)
            ).report_run_id,
            window_id=window.report.report_id,
            window_run_id=window.window_run_id,
            window_year_run_id=window.year_run_ids[0],
        )


@pytest.fixture
def one_year_window(
    owner_sessions: sessionmaker[Session], catalog: CatalogRows
) -> StoredWindow:
    """Store a one-year budget window with one budget-window run and its year's run."""
    with owner_sessions.begin() as session:
        return store_window(
            session, catalog, years=(2026,), settings=RunSettings(VERSIONS)
        )


@pytest.fixture
def service(
    managed_v2_roles: ManagedV2Roles,
    v2_sessions_as_role: Callable[[str], sessionmaker[Session]],
) -> V2UserReportService:
    """Return the saved-report service, its Sessions acting as API v1's runtime role."""
    return V2UserReportService(
        UserReportDatabaseSession(v2_sessions_as_role(managed_v2_roles.runtime)),
        default_legacy_references(),
    )


def client_for_browser(
    service: V2UserReportService, browsers: list[UUID]
) -> TestClient:
    """Serve the saved-report routes to a new signed-out browser, as its owner."""
    principal = UnauthenticatedPrincipal(user_id=uuid4())
    browsers.append(principal.user_id)
    client, _flask_calls = user_route_client(
        require_user=lambda: principal,
        v2_user_report_service_factory=lambda: service,
    )
    return client


def as_json(fields: dict[str, Any]) -> dict[str, Any]:
    return {
        name: str(value) if isinstance(value, UUID) else value
        for name, value in fields.items()
    }


def save(client: TestClient, **fields: Any) -> Response:
    return client.post(
        f"{SAVED_REPORTS}{COUNTRY}", json=as_json({"country_id": "us", **fields})
    )


def saved_item(client: TestClient, **fields: Any) -> dict[str, Any]:
    response = save(client, **fields)
    assert response.status_code == 201, response.text
    return response.json()["result"]["item"]


def change(client: TestClient, saved_report_id: str, **fields: Any) -> Response:
    return client.patch(
        f"{SAVED_REPORTS}/{saved_report_id}{COUNTRY}", json=as_json(fields)
    )


def changed_item(
    client: TestClient, saved_report_id: str, **fields: Any
) -> dict[str, Any]:
    response = change(client, saved_report_id, **fields)
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]


def read_item(client: TestClient, path: str) -> dict[str, Any]:
    response = client.get(f"{path}{COUNTRY}")
    assert response.status_code == 200, response.text
    return response.json()["result"]["item"]


def report_and_run(item: dict[str, Any]) -> tuple[str | None, str | None]:
    return item["report_id"], item["current_run_id"]


def test_every_read_answers_the_run_a_report_was_saved_with(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)

    created = saved_item(
        client, report_id=reports.economy_id, current_run_id=reports.economy_run_id
    )
    listed = client.get(f"{SAVED_REPORTS}{COUNTRY}")
    # Anyone holding the link, with no credential.
    shared_client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )
    shared = read_item(shared_client, f"/v2/shared-reports/{created['id']}")

    assert listed.status_code == 200, listed.text
    assert [item["current_run_id"] for item in listed.json()["result"]["items"]] == [
        str(reports.economy_run_id)
    ]
    for item in (
        created,
        read_item(client, f"{SAVED_REPORTS}/{created['id']}"),
        shared,
    ):
        assert report_and_run(item) == (
            str(reports.economy_id),
            str(reports.economy_run_id),
        )


def test_a_saved_budget_window_stores_its_budget_window_run(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)

    created = saved_item(
        client,
        report_id=reports.window_id,
        budget_window_years=2,
        current_run_id=reports.window_run_id,
    )

    assert report_and_run(created) == (
        str(reports.window_id),
        str(reports.window_run_id),
    )
    assert report_and_run(read_item(client, f"{SAVED_REPORTS}/{created['id']}")) == (
        str(reports.window_id),
        str(reports.window_run_id),
    )


def test_a_report_saved_without_a_run_has_no_current_run(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)

    detailed_save = saved_item(client, report_id=reports.economy_id)
    v1_report = saved_item(client, legacy_report_id=615)

    assert "current_run_id" in detailed_save
    assert detailed_save["current_run_id"] is None
    assert "current_run_id" in v1_report
    assert v1_report["current_run_id"] is None


# Each refused save: the saved report's fields, from the stored reports.
REFUSED_SAVES: dict[str, Callable[[ReportsWithRuns], dict[str, Any]]] = {
    "a-run-of-another-report": lambda stored: {
        "report_id": stored.economy_id,
        "current_run_id": stored.other_run_id,
    },
    "a-budget-window-run-of-another-report": lambda stored: {
        "report_id": stored.economy_id,
        "current_run_id": stored.window_run_id,
    },
    "a-year-of-the-budget-window": lambda stored: {
        "report_id": stored.window_id,
        "budget_window_years": 2,
        "current_run_id": stored.window_year_run_id,
    },
    "no-such-run": lambda stored: {
        "report_id": stored.economy_id,
        "current_run_id": UUID("5f8e2d1c-3b4a-4c6d-8e9f-0a1b2c3d4e5f"),
    },
    "a-v1-report-output": lambda stored: {
        "legacy_report_id": 615,
        "current_run_id": stored.economy_run_id,
    },
}


@pytest.mark.parametrize(
    "refused_fields", list(REFUSED_SAVES.values()), ids=list(REFUSED_SAVES)
)
def test_a_current_run_that_is_not_one_of_the_reports_own_is_refused(
    browsers: list[UUID],
    reports: ReportsWithRuns,
    service: V2UserReportService,
    refused_fields: Callable[[ReportsWithRuns], dict[str, Any]],
) -> None:
    client = client_for_browser(service, browsers)
    fields = refused_fields(reports)

    response = save(client, **fields)
    listed = client.get(f"{SAVED_REPORTS}{COUNTRY}")

    assert response.status_code == 400, response.text
    assert str(fields["current_run_id"]) in response.json()["message"]
    assert listed.json()["result"]["items"] == []


def test_the_owner_moves_keeps_and_clears_the_current_run(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)
    saved_id = saved_item(
        client, report_id=reports.economy_id, current_run_id=reports.economy_run_id
    )["id"]

    moved = changed_item(client, saved_id, current_run_id=reports.newer_economy_run_id)
    renamed = changed_item(client, saved_id, name="Renamed")
    refused = change(client, saved_id, current_run_id=reports.other_run_id)
    after_refusal = read_item(client, f"{SAVED_REPORTS}/{saved_id}")
    cleared = changed_item(client, saved_id, current_run_id=None)

    assert moved["current_run_id"] == str(reports.newer_economy_run_id)
    assert (renamed["name"], renamed["current_run_id"]) == (
        "Renamed",
        str(reports.newer_economy_run_id),
    )
    assert refused.status_code == 400, refused.text
    assert after_refusal["current_run_id"] == str(reports.newer_economy_run_id)
    assert report_and_run(cleared) == (str(reports.economy_id), None)


def test_naming_another_report_clears_the_current_run_unless_one_of_its_runs_is_sent(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)
    saved_id = saved_item(
        client, report_id=reports.economy_id, current_run_id=reports.economy_run_id
    )["id"]

    same_report = changed_item(client, saved_id, report_id=reports.economy_id)
    refused = change(
        client,
        saved_id,
        report_id=reports.other_id,
        current_run_id=reports.economy_run_id,
    )
    after_refusal = read_item(client, f"{SAVED_REPORTS}/{saved_id}")
    other_report = changed_item(client, saved_id, report_id=reports.other_id)
    with_its_run = changed_item(
        client,
        saved_id,
        report_id=reports.economy_id,
        current_run_id=reports.economy_run_id,
    )
    window = changed_item(
        client,
        saved_id,
        report_id=reports.window_id,
        budget_window_years=2,
        current_run_id=reports.window_run_id,
    )

    assert report_and_run(same_report) == (
        str(reports.economy_id),
        str(reports.economy_run_id),
    )
    assert refused.status_code == 400, refused.text
    assert report_and_run(after_refusal) == report_and_run(same_report)
    assert report_and_run(other_report) == (str(reports.other_id), None)
    assert report_and_run(with_its_run) == report_and_run(same_report)
    assert report_and_run(window) == (
        str(reports.window_id),
        str(reports.window_run_id),
    )


def test_an_update_refuses_a_run_the_saved_report_cannot_have(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    client = client_for_browser(service, browsers)
    v1_report_id = saved_item(client, legacy_report_id=615)["id"]
    window_id = saved_item(
        client,
        report_id=reports.window_id,
        budget_window_years=2,
        current_run_id=reports.window_run_id,
    )["id"]

    v1_report = change(client, v1_report_id, current_run_id=reports.economy_run_id)
    window_year = change(client, window_id, current_run_id=reports.window_year_run_id)

    for refused_update, run_id in (
        (v1_report, reports.economy_run_id),
        (window_year, reports.window_year_run_id),
    ):
        assert refused_update.status_code == 400, refused_update.text
        assert str(run_id) in refused_update.json()["message"]
    assert (
        read_item(client, f"{SAVED_REPORTS}/{v1_report_id}")["current_run_id"] is None
    )
    assert read_item(client, f"{SAVED_REPORTS}/{window_id}")["current_run_id"] == str(
        reports.window_run_id
    )


def test_only_the_owner_changes_a_saved_reports_current_run(
    browsers: list[UUID], reports: ReportsWithRuns, service: V2UserReportService
) -> None:
    owner = client_for_browser(service, browsers)
    reader = client_for_browser(service, browsers)
    saved_id = saved_item(
        owner, report_id=reports.economy_id, current_run_id=reports.economy_run_id
    )["id"]
    # The reader saves something, so it is a user of its own.
    saved_item(reader, report_id=reports.economy_id)

    refused = change(reader, saved_id, current_run_id=reports.newer_economy_run_id)

    assert refused.status_code == 404, refused.text
    assert read_item(owner, f"{SAVED_REPORTS}/{saved_id}")["current_run_id"] == str(
        reports.economy_run_id
    )


def test_a_one_year_budget_window_stores_its_budget_window_run(
    browsers: list[UUID], one_year_window: StoredWindow, service: V2UserReportService
) -> None:
    """A one-year window is saved with no window size, yet runs as a budget window.

    The saved report stores ``budget_window_years`` as null, as for a report
    with no window, but its current run is its budget-window run, and the run
    of its one year is refused.
    """
    client = client_for_browser(service, browsers)
    window_id = one_year_window.report.report_id
    (year_run_id,) = one_year_window.year_run_ids

    created = saved_item(
        client, report_id=window_id, current_run_id=one_year_window.window_run_id
    )
    refused = save(client, report_id=window_id, current_run_id=year_run_id)

    assert created["budget_window_years"] is None
    assert report_and_run(created) == (
        str(window_id),
        str(one_year_window.window_run_id),
    )
    assert refused.status_code == 400, refused.text
    assert str(year_run_id) in refused.json()["message"]


def test_the_owner_moves_a_saved_budget_window_to_an_economy_reports_run(
    browsers: list[UUID],
    owner_sessions: sessionmaker[Session],
    reports: ReportsWithRuns,
    service: V2UserReportService,
) -> None:
    """Moving from a budget-window run to a report run switches the stored column.

    The update names an economy report and one of its report runs: the run
    moves from the budget-window column to the report-run column, which the
    database's checks accept.
    """
    client = client_for_browser(service, browsers)
    saved_id = saved_item(
        client,
        report_id=reports.window_id,
        budget_window_years=2,
        current_run_id=reports.window_run_id,
    )["id"]

    moved = changed_item(
        client,
        saved_id,
        report_id=reports.economy_id,
        budget_window_years=None,
        current_run_id=reports.economy_run_id,
    )
    with owner_sessions() as session:
        stored = session.get(UserReportAssociation, UUID(saved_id))
        assert stored is not None
        stored_runs = (
            stored.current_report_run_id,
            stored.current_budget_window_run_id,
        )

    assert report_and_run(moved) == (
        str(reports.economy_id),
        str(reports.economy_run_id),
    )
    assert moved["budget_window_years"] is None
    assert stored_runs == (reports.economy_run_id, None)

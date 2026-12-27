"""An update of a user-report association that names only an API v1 report.

A user-report association names an API v2 report (``report_id``) or an API
v1 report (``legacy_report_id``). An update naming an API v2 report, and no
API v1 report number, for one that names an API v1 report keeps the row, and
its ID and link, and drops the number, as an update of a user-household or
user-policy association does. A team report is updated by the same checks.
The routes run the real services on SQLite's copy of the v2 schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import UserReportCreateFields
from tests.unit.v2.test_user_report_household_service import (
    COUNTRY,
    store_reports,
)
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from uuid import UUID

    from fastapi.testclient import TestClient
    from httpx import Response

    from policyengine_api.services.v2.identity.types import UserReportPrincipal
    from policyengine_api.services.v2.user_reports.types import UserReportRead
    from tests.unit.v2.test_user_report_household_service import SocietyWideReports
    from tests.unit.v2.user_service_support import V2Store

API_V1_REPORT_ID = 615
OTHER_API_V1_REPORT_ID = 616
TEAM_SERVER = TeamReportPrincipal(client_id="AllowedServerClient0000000000001")
# Each kind of association, with the path and the principal of its routes.
PATHS: dict[str, tuple[str, UserReportPrincipal]] = {
    "user's report": ("/v2/user-reports", ALICE),
    "team report": ("/v2/team-reports", TEAM_SERVER),
}


@dataclass(frozen=True)
class ReferenceStore:
    """The SQLite store, its API v2 reports, the service and a routes' client."""

    store: V2Store
    reports: SocietyWideReports
    user_reports: V2UserReportService
    client: TestClient

    def saved(self, kind: str, **reference: Any) -> UserReportRead:
        """Store an association of this kind naming ``reference``."""
        return self.user_reports.create_user_report(
            principal=PATHS[kind][1],
            association_input=UserReportCreateFields(
                country_id="us", name="My report", **reference
            ),
        )

    def patch(self, kind: str, association_id: UUID, **fields: Any) -> Response:
        return self.client.patch(
            f"{PATHS[kind][0]}/{association_id}{COUNTRY}", json=fields
        )

    def references(self, association_id: UUID) -> tuple[UUID | None, int | None]:
        with self.store.sessions() as session:
            row = session.get(UserReportAssociation, association_id)
            assert row is not None
            return row.report_id, row.legacy_report_id


@pytest.fixture
def reference_store() -> Iterator[ReferenceStore]:
    with v2_store() as store:
        reports, _model_id, _version_id = store_reports(store)
        user_reports = V2UserReportService(
            UserReportDatabaseSession(store.sessions), default_legacy_references()
        )
        client, _flask_calls = user_route_client(
            require_user=lambda: ALICE,
            require_team_report_server=lambda: TEAM_SERVER,
            v2_user_report_service_factory=lambda: user_reports,
        )
        yield ReferenceStore(
            store=store, reports=reports, user_reports=user_reports, client=client
        )


@pytest.mark.parametrize("kind", list(PATHS))
def test_naming_an_api_v2_report_keeps_the_saved_row_and_clears_its_v1_number(
    reference_store: ReferenceStore, *, kind: str
) -> None:
    saved = reference_store.saved(kind, legacy_report_id=API_V1_REPORT_ID)
    reports = reference_store.reports

    response = reference_store.patch(
        kind,
        saved.id,
        report_id=str(reports.economy_id),
        current_run_id=str(reports.economy_run_id),
    )

    assert response.status_code == 200, response.text
    item = response.json()["result"]["item"]
    assert (item["id"], item["name"]) == (str(saved.id), "My report")
    assert (item["report_id"], item["legacy_report_id"], item["current_run_id"]) == (
        str(reports.economy_id),
        None,
        str(reports.economy_run_id),
    )
    # A person's report takes their newest request for one of the new report's
    # runs, and they made none; a team report takes the time of the update.
    assert (item["last_run_at"] is None) == (kind == "user's report")
    assert reference_store.references(saved.id) == (reports.economy_id, None)


@pytest.mark.parametrize("kind", list(PATHS))
def test_naming_a_budget_window_takes_the_windows_number_of_years(
    reference_store: ReferenceStore, *, kind: str
) -> None:
    saved = reference_store.saved(
        kind, legacy_report_id=API_V1_REPORT_ID, budget_window_years=10
    )
    window_id = reference_store.reports.window_id

    refused = reference_store.patch(kind, saved.id, report_id=str(window_id))
    response = reference_store.patch(
        kind, saved.id, report_id=str(window_id), budget_window_years=3
    )

    assert refused.status_code == 400, refused.text
    assert response.status_code == 200, response.text
    item = response.json()["result"]["item"]
    assert (item["report_id"], item["budget_window_years"]) == (str(window_id), 3)
    assert reference_store.references(saved.id) == (window_id, None)


@pytest.mark.parametrize("kind", list(PATHS))
def test_an_update_that_would_name_both_reports_is_refused(
    reference_store: ReferenceStore, *, kind: str
) -> None:
    """Naming both is, and so is an API v1 report beside a named API v2 one."""
    economy_id = reference_store.reports.economy_id
    by_number = reference_store.saved(kind, legacy_report_id=API_V1_REPORT_ID)
    by_report = reference_store.saved(kind, report_id=economy_id)

    refused = [
        reference_store.patch(
            kind,
            by_number.id,
            report_id=str(economy_id),
            legacy_report_id=OTHER_API_V1_REPORT_ID,
        ),
        reference_store.patch(
            kind, by_report.id, legacy_report_id=OTHER_API_V1_REPORT_ID
        ),
    ]

    assert [response.status_code for response in refused] == [400, 400], [
        response.text for response in refused
    ]
    assert reference_store.references(by_number.id) == (None, API_V1_REPORT_ID)
    assert reference_store.references(by_report.id) == (economy_id, None)

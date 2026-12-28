"""Team reports and the household links of user-report associations.

A team report is a user-report association with no user, which a server
holding the team-report permission writes through ``/v2/team-reports``. A
household link (a ``user_report_user_households`` row) names its user-report
association together with the link's user, so no link names a team report.
The link routes find only the principal's own user-report associations, so
none reaches a team report; the shared read of a team report lists no
households; and a team report's update naming another report reads no links
to move. The routes run the real services on SQLite's copy of the v2 schema,
with ``StoringHouseholdReportCreator`` in place of the simulation service.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from policyengine_api.data.v2.models import UserReportAssociation
from policyengine_api.services.v2.households.database_session import (
    HouseholdDatabaseSession,
)
from policyengine_api.services.v2.households.services import V2HouseholdService
from policyengine_api.services.v2.identity.types import TeamReportPrincipal
from policyengine_api.services.v2.user_households.database_session import (
    UserHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_households.services import (
    V2UserHouseholdService,
)
from policyengine_api.services.v2.user_report_households.database_session import (
    UserReportHouseholdDatabaseSession,
)
from policyengine_api.services.v2.user_report_households.moves.services import (
    read_report_moves,
)
from policyengine_api.services.v2.user_report_households.services import (
    V2UserReportHouseholdService,
)
from policyengine_api.services.v2.user_report_households.validators import (
    require_link_owner,
)
from policyengine_api.services.v2.user_reports import services as user_report_services
from policyengine_api.services.v2.user_reports.database_session import (
    UserReportDatabaseSession,
)
from policyengine_api.services.v2.user_reports.services import V2UserReportService
from policyengine_api.services.v2.user_reports.types import (
    UserReportCreateFields,
    UserReportUpdateInput,
)
from policyengine_api.services.v2.user_reports.validators import (
    UserReportNotFoundError,
)
from tests.unit.v2.sqlite_report_rows import report_service
from tests.unit.v2.test_user_report_household_service import (
    COUNTRY,
    LinkStore,
    client_for,
    link,
    link_rows,
    linked_item,
    listed,
    shared_households,
    store_reports,
    stored_household,
    user_household,
    user_report,
)
from tests.unit.v2.user_report_household_support import StoringHouseholdReportCreator
from tests.unit.v2.user_route_support import user_route_client
from tests.unit.v2.user_service_support import (
    ALICE,
    default_legacy_references,
    v2_store,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlmodel import Session

    from policyengine_api.services.v2.user_report_households.moves.types import (
        ReportLinkMoves,
    )

# A server holding the team-report permission.
TEAM_SERVER = TeamReportPrincipal(client_id="AllowedServerClient0000000000001")


@pytest.fixture
def team_store() -> Iterator[LinkStore]:
    """Yield the link tests' store, with a user-report service that can move links."""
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
            ),
            user_households=V2UserHouseholdService(
                UserHouseholdDatabaseSession(store.sessions)
            ),
            households=households,
        )


def team_report(team_store: LinkStore, report_id: UUID) -> UUID:
    """Store the team server's team report naming ``report_id``; return its ID."""
    return team_store.user_reports.create_user_report(
        principal=TEAM_SERVER,
        association_input=UserReportCreateFields(country_id="us", report_id=report_id),
    ).id


def test_only_a_users_association_has_an_owner_links_can_name() -> None:
    users_association = UserReportAssociation(
        id=uuid4(), user_id=uuid4(), country_id="us", legacy_report_id=615
    )
    team_association = UserReportAssociation(
        id=uuid4(),
        user_id=None,
        created_by_client_id=TEAM_SERVER.client_id,
        country_id="us",
        legacy_report_id=615,
    )

    assert require_link_owner(users_association) == users_association.user_id
    with pytest.raises(UserReportNotFoundError, match=str(team_association.id)):
        require_link_owner(team_association)


def test_the_link_routes_find_no_team_report(team_store: LinkStore) -> None:
    """A user naming a team report gets 404, as for another user's association."""
    team_report_id = team_report(team_store, team_store.reports.economy_id)
    user_household_id = user_household(team_store, stored_household(team_store))
    client = client_for(team_store)
    link_path = f"/v2/user-reports/{team_report_id}/households/{uuid4()}{COUNTRY}"

    responses = [
        listed(client, team_report_id),
        link(client, team_report_id, user_household_id),
        client.patch(link_path, json={"current_run_id": str(uuid4())}),
        client.delete(link_path),
    ]

    assert [response.status_code for response in responses] == [404] * 4, [
        response.text for response in responses
    ]
    assert link_rows(team_store) == 0
    assert team_store.creator.requests == []


def test_the_shared_read_of_a_team_report_lists_no_households(
    team_store: LinkStore,
) -> None:
    """Whatever its ``show_households`` is, because no link can name it.

    Nor does the shared read of a user's association of the same report,
    whose household its owner doesn't show.
    """
    reports = team_store.reports
    team_report_id = team_report(team_store, reports.economy_id)
    users_report_id = user_report(team_store, reports.economy_id)
    linked_item(
        client_for(team_store),
        users_report_id,
        user_household(team_store, stored_household(team_store)),
    )

    hidden = shared_households(team_store, team_report_id)
    updated = team_store.user_reports.patch_user_report(
        principal=TEAM_SERVER,
        country_id="us",
        association_id=team_report_id,
        association_input=UserReportUpdateInput(show_households=True),
    )

    assert updated.show_households is True
    assert hidden == shared_households(team_store, team_report_id) == []
    assert shared_households(team_store, users_report_id) == []


def test_a_team_reports_update_naming_another_report_reads_no_links_to_move(
    team_store: LinkStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a user's update naming another report reads, and moves, its links.

    A user's association and the team report name one economy report, and
    the user's has a link. Both updates name the same other report.
    """
    reports = team_store.reports
    team_report_id = team_report(team_store, reports.economy_id)
    users_report_id = user_report(team_store, reports.economy_id)
    users_link = linked_item(
        client_for(team_store),
        users_report_id,
        user_household(team_store, stored_household(team_store)),
    )
    team_store.creator.requests.clear()
    links_read_for: list[UUID] = []

    def recording_read_report_moves(
        session: Session, *, user_report: UserReportAssociation, report_id: UUID | None
    ) -> ReportLinkMoves | None:
        links_read_for.append(user_report.id)
        return read_report_moves(session, user_report=user_report, report_id=report_id)

    monkeypatch.setattr(
        user_report_services, "read_report_moves", recording_read_report_moves
    )
    client, _flask_calls = user_route_client(
        require_user=lambda: ALICE,
        require_team_report_server=lambda: TEAM_SERVER,
        v2_user_report_service_factory=lambda: team_store.user_reports,
        v2_user_report_household_service_factory=lambda: team_store.links,
    )
    new_report = {"report_id": str(reports.baseline_only_id)}

    team_update = client.patch(
        f"/v2/team-reports/{team_report_id}{COUNTRY}", json=new_report
    )
    users_update = client.patch(
        f"/v2/user-reports/{users_report_id}{COUNTRY}", json=new_report
    )

    assert team_update.status_code == 200, team_update.text
    assert team_update.json()["result"]["item"]["report_id"] == str(
        reports.baseline_only_id
    )
    assert users_update.status_code == 200, users_update.text
    assert links_read_for == [users_report_id]
    # Only the user's link got a household report under the new report.
    assert [requester for _input, requester in team_store.creator.requests] == [ALICE]
    moved_links = listed(client, users_report_id).json()["result"]["items"]
    assert [moved["id"] for moved in moved_links] == [users_link["id"]]
    assert moved_links[0]["report_id"] != users_link["report_id"]

"""Who may create, read, change and delete team reports, and what they run.

A team report is a user-report association with no user. Only a server whose
Auth0 client-credentials token, from API v1's own tenant, carries the
team-report permission may create, read, change or delete one, through
``/v2/team-reports``; every other caller is refused before the service runs.
Like every server's, that token also needs the server access permission, or
API v1 refuses it before routing.
The routes call the same ``V2UserReportService`` functions as
``/v2/user-reports``. Requests go through the ASGI application production
serves, with real RS256 tokens.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from policyengine_api.services.v2.identity.types import (
    UnauthenticatedPrincipal,
    UserPrincipal,
)
from policyengine_api.services.v2.user_reports.types import UserReportRead
from policyengine_api.services.v2.user_reports.validators import (
    TeamReportReferenceError,
)
from tests.unit.credential_token_support import (
    ALLOWED_CLIENT_ID,
    SECOND_ALLOWED_CLIENT_ID,
    SERVER_ACCESS_PERMISSION,
    bearer,
    configure_credentials,
    server_token,
    user_token,
)
from tests.unit.v2.user_route_support import (
    BROWSER_USER_ID,
    RecordingService,
    user_route_client,
)

if TYPE_CHECKING:
    from collections.abc import Callable

TEAM_REPORTS = "/v2/team-reports"
COUNTRY = "?country_id=us"
TEAM_REPORT_PERMISSION = "team_reports:write"
# A team server's scope: every server's permission, and the team reports'.
TEAM_REPORT_SCOPE = f"{SERVER_ACCESS_PERMISSION} {TEAM_REPORT_PERMISSION}"
ASSOCIATION_ID = UUID("1b0f6a52-7f7e-4a3c-9d2e-5c4b3a291807")
REPORT_ID = UUID("2c1e7b63-8a8f-4b4d-8e3f-6d5c4b3a2918")
CREATED_AT = datetime(2026, 12, 9, tzinfo=UTC)
TEAM_REPORT = UserReportRead(
    id=ASSOCIATION_ID,
    country_id="us",
    # A team report has no user.
    user_id=None,
    report_id=REPORT_ID,
    legacy_report_id=None,
    name="HB 1 as introduced",
    description=None,
    user_policy_id=None,
    baseline_user_policy_id=None,
    source_note=None,
    provisions=None,
    validation=None,
    budget_window_years=None,
    last_run_at=None,
    current_run_id=None,
    owner_chooses_run=True,
    copied_from_user_report_id=None,
    archived=False,
    show_households=False,
    created_at=CREATED_AT,
    updated_at=CREATED_AT,
)
CREATE_BODY = {"country_id": "us", "report_id": str(REPORT_ID), "name": "HB 1"}


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    """Return a recording user-report service; the credentials use the test keys."""
    configure_credentials(monkeypatch)
    return RecordingService(next_result=TEAM_REPORT)


def send_every_request(service: RecordingService, headers: dict[str, str]) -> list[int]:
    """Send a create, a read, a change and a deletion; return their status codes."""
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )
    team_report_path = f"{TEAM_REPORTS}/{ASSOCIATION_ID}{COUNTRY}"
    return [
        client.post(
            f"{TEAM_REPORTS}{COUNTRY}", json=CREATE_BODY, headers=headers
        ).status_code,
        client.get(team_report_path, headers=headers).status_code,
        client.patch(
            team_report_path, json={"name": "HB 1 as amended"}, headers=headers
        ).status_code,
        client.delete(team_report_path, headers=headers).status_code,
    ]


def authorization(token: str) -> dict[str, str]:
    return {"Authorization": bearer(token)}


@pytest.mark.parametrize(
    "permission_claims",
    [
        {"scope": TEAM_REPORT_SCOPE},
        {"scope": f"read:reports {TEAM_REPORT_SCOPE}"},
        # server_token's own scope holds the server access permission.
        {"permissions": ["read:reports", TEAM_REPORT_PERMISSION]},
    ],
    ids=["scope", "one-of-several-scopes", "permissions-claim"],
)
def test_a_server_with_the_permission_runs_the_user_report_service(
    service: RecordingService, permission_claims: dict[str, Any]
) -> None:
    statuses = send_every_request(
        service, authorization(server_token(**permission_claims))
    )

    assert statuses == [201, 200, 200, 204]
    assert [name for name, _arguments in service.calls] == [
        "create_user_report",
        "get_user_report",
        "patch_user_report",
        "delete_user_report",
    ]
    for _name, arguments in service.calls:
        principal = arguments["principal"]
        assert not isinstance(principal, (UserPrincipal, UnauthenticatedPrincipal))
        assert principal.client_id == ALLOWED_CLIENT_ID


def test_each_request_names_the_server_client_that_sent_it(
    service: RecordingService,
) -> None:
    statuses = send_every_request(
        service,
        authorization(server_token(SECOND_ALLOWED_CLIENT_ID, scope=TEAM_REPORT_SCOPE)),
    )

    assert statuses == [201, 200, 200, 204]
    assert {arguments["principal"].client_id for _name, arguments in service.calls} == {
        SECOND_ALLOWED_CLIENT_ID
    }


def test_the_create_answers_the_team_report_with_no_user(
    service: RecordingService,
) -> None:
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )

    response = client.post(
        f"{TEAM_REPORTS}{COUNTRY}",
        json=CREATE_BODY,
        headers=authorization(server_token(scope=TEAM_REPORT_SCOPE)),
    )

    assert response.status_code == 201, response.text
    item = response.json()["result"]["item"]
    assert (item["id"], item["user_id"]) == (str(ASSOCIATION_ID), None)
    _name, arguments = service.calls[0]
    assert arguments["association_input"].model_dump(exclude_unset=True) == {
        "country_id": "us",
        "report_id": REPORT_ID,
        "name": "HB 1",
    }


# Each caller's headers are built when its test runs: a token expires ten
# minutes after it is signed, and a test may run long after collection.
@pytest.mark.parametrize(
    ("caller_headers", "expected_status"),
    [
        (dict, 401),
        # The team-report permission alone: API v1 refuses the server first.
        (lambda: authorization(server_token(scope=TEAM_REPORT_PERMISSION)), 401),
        (lambda: authorization(server_token()), 403),
        (
            lambda: authorization(
                server_token(
                    scope=f"{SERVER_ACCESS_PERMISSION} read:reports write:user_reports"
                )
            ),
            403,
        ),
        (lambda: authorization(server_token(permissions=["read:reports"])), 403),
        # A user's token is never a team's, whatever permission it carries.
        (lambda: authorization(user_token(scope=TEAM_REPORT_PERMISSION)), 403),
        (
            lambda: authorization(user_token(permissions=[TEAM_REPORT_PERMISSION])),
            403,
        ),
        (lambda: {"PolicyEngine-Unauthenticated-User": str(BROWSER_USER_ID)}, 401),
    ],
    ids=[
        "no-credential",
        "server-with-the-team-permission-alone",
        "server-with-only-the-access-permission",
        "server-with-other-scopes",
        "server-with-other-permissions",
        "user-token-with-scope",
        "user-token-with-permission",
        "signed-out-browser",
    ],
)
def test_every_other_caller_is_refused_before_the_service_runs(
    service: RecordingService,
    caller_headers: Callable[[], dict[str, str]],
    expected_status: int,
) -> None:
    statuses = send_every_request(service, caller_headers())

    assert statuses == [expected_status] * 4
    assert service.calls == []


def test_archiving_a_team_report_is_refused(service: RecordingService) -> None:
    """The service refuses ``archived`` for a team report, and the route answers 400.

    A team report is in nobody's list, so there is nothing to take it out of.
    """
    message = "A team report can't be archived"
    service.error = TeamReportReferenceError(message)
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )

    response = client.patch(
        f"{TEAM_REPORTS}/{ASSOCIATION_ID}{COUNTRY}",
        json={"archived": True},
        headers=authorization(server_token(scope=TEAM_REPORT_SCOPE)),
    )

    assert response.status_code == 400, response.text
    assert response.json() == {"status": "error", "message": message}
    [(name, arguments)] = service.calls
    assert name == "patch_user_report"
    assert arguments["association_input"].model_dump(exclude_unset=True) == {
        "archived": True
    }


def test_a_server_forwarding_a_user_still_writes_a_team_report(
    service: RecordingService,
) -> None:
    """The team routes read no forwarded user, so the report still has none."""
    headers = {
        **authorization(server_token(scope=TEAM_REPORT_SCOPE)),
        "PolicyEngine-User-Authorization": bearer(user_token()),
    }

    statuses = send_every_request(service, headers)

    assert statuses == [201, 200, 200, 204]
    assert {
        type(arguments["principal"]).__name__ for _name, arguments in service.calls
    } == {"TeamReportPrincipal"}


def test_a_body_over_256_kibibytes_is_refused(service: RecordingService) -> None:
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )

    response = client.post(
        f"{TEAM_REPORTS}{COUNTRY}",
        content=b"{" + b" " * (256 * 1024) + b"}",
        headers={
            **authorization(server_token(scope=TEAM_REPORT_SCOPE)),
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 413, response.text
    assert service.calls == []


def test_openapi_lists_the_team_report_routes_and_their_refusals(
    service: RecordingService,
) -> None:
    client, _flask_calls = user_route_client(
        require_user=None, v2_user_report_service_factory=lambda: service
    )

    paths = client.get("/v2/openapi.json").json()["paths"]

    team_report_path = f"{TEAM_REPORTS}/{{association_id}}"
    assert set(paths.get(TEAM_REPORTS, {})) == {"post"}
    assert set(paths.get(team_report_path, {})) == {"get", "patch", "delete"}
    operations = {
        "post": paths[TEAM_REPORTS]["post"],
        **{
            method: paths[team_report_path][method]
            for method in ("get", "patch", "delete")
        },
    }
    for method, operation in operations.items():
        assert {"401", "403", "404"} <= set(operation["responses"]), method
        assert TEAM_REPORT_PERMISSION in operation["description"], method
    for method in ("post", "patch", "delete"):
        assert "413" in operations[method]["responses"], method

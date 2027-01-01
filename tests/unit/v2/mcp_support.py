"""Shared helpers for tests of API v2's MCP server at ``/v2/mcp``.

Requests go through the ASGI application production serves, with real RS256
tokens. The users' tenant (``ISSUER``) issues API v1's tokens (``AUDIENCE``);
the MCP tenant (``MCP_ISSUER``), with its own signing key, issues the MCP
server's (``MCP_RESOURCE_URL``), whose ``sub`` is ``MCP_SUBJECT_PREFIX``
followed by the person's ``sub`` in the users' tenant. The decoder this
module installs checks each token's issuer, key and audience, as Auth0's keys
and ``JWTDecoder`` do in production.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from flask import Flask, jsonify

from policyengine_api.asgi_factory import create_asgi_app
from policyengine_api.data.v2.models import UserType
from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
from policyengine_api.libs import user_auth
from policyengine_api.migration_flags import (
    RouteImplementation,
    RouteImplementationSettings,
)
from policyengine_api.services.v2.user_reports.types import UserReportRead
from policyengine_api.services.v2.user_types.validators import (
    UserTypeBelowMinimumError,
)
from tests.unit.credential_token_support import (
    AUDIENCE,
    BROWSER_SIGN_IN_CLIENT_ID,
    ISSUER,
    SERVER_ISSUER,
    SERVER_ISSUER_ENV,
    SERVER_SIGNING_KEY,
    SIGNING_KEY,
    USER_SUBJECT,
    StaticJWKClient,
    bearer,
    signed_token,
)

if TYPE_CHECKING:
    import httpx
    import pytest

    from policyengine_api.services.v2.identity.types import AccountPrincipal

MCP_HOST = "mcp.example.test"
MCP_RESOURCE_URL = f"https://{MCP_HOST}/v2/mcp"
RESOURCE_METADATA_URL = (
    f"https://{MCP_HOST}/.well-known/oauth-protected-resource/v2/mcp"
)
APP_URL = "https://app.example.test"
MCP_RESOURCE_URL_ENV = "PUBLIC_API_MCP_RESOURCE_URL"
APP_URL_ENV = "POLICYENGINE_APP_URL"
# The MCP tenant: the Auth0 tenant that issues the assistants' tokens.
MCP_ISSUER = "https://mcp-auth.example.test/"
MCP_ISSUER_ENV = "PUBLIC_API_MCP_AUTH_ISSUER"
MCP_SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
# The start of every MCP tenant user's sub: its sign-in connection's prefix.
MCP_SUBJECT_PREFIX = "oauth2|policyengine-users|"
GOOGLE_CONNECTED_APPS_FILE_ENV = "PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE"
GOOGLE_CONNECTED_APPS_PATH = "/.well-known/google-connected-apps"
ADMINS_ONLY_MESSAGE = "Only admins can use this server for now"
ACCOUNT_UNAVAILABLE_MESSAGE = (
    "Your PolicyEngine account can't be checked now; try again later"
)
READ_TOOL_NAMES = frozenset(
    {
        "list_saved_reports",
        "read_saved_report",
        "list_saved_reforms",
        "read_saved_reform",
        "list_saved_households",
        "read_saved_household",
        "search_parameters",
        "search_variables",
    }
)
# A protocol version that needs no initialize request before each call.
PROTOCOL_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}
CREATED_AT = datetime(2026, 11, 1, 9, tzinfo=UTC)


def configure_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure API v1's user tokens and the MCP server, with the test keys."""
    monkeypatch.setenv(user_auth.PUBLIC_API_AUTH_ISSUER_ENV, ISSUER)
    monkeypatch.setenv(user_auth.PUBLIC_API_AUTH_AUDIENCE_ENV, AUDIENCE)
    monkeypatch.setenv(SERVER_ISSUER_ENV, SERVER_ISSUER)
    monkeypatch.setenv(MCP_RESOURCE_URL_ENV, MCP_RESOURCE_URL)
    monkeypatch.setenv(MCP_ISSUER_ENV, MCP_ISSUER)
    monkeypatch.setenv(APP_URL_ENV, APP_URL)
    monkeypatch.delenv(GOOGLE_CONNECTED_APPS_FILE_ENV, raising=False)
    signing_keys = {
        ISSUER: SIGNING_KEY,
        SERVER_ISSUER: SERVER_SIGNING_KEY,
        MCP_ISSUER: MCP_SIGNING_KEY,
    }
    monkeypatch.setattr(
        user_auth,
        "_decoder",
        lambda issuer, audience: user_auth.JWTDecoder(
            issuer,
            audience,
            jwks_client=StaticJWKClient(signing_key=signing_keys[issuer]),
        ),
    )


def mcp_token(account_id: str = USER_SUBJECT, **claims: object) -> str:
    """Return the MCP tenant's token of a signed-in person for the MCP address.

    Its ``sub`` is the MCP tenant's user ID: ``MCP_SUBJECT_PREFIX`` followed
    by ``account_id``, the person's ``sub`` in the users' tenant. ``claims``
    replace the defaults, so a test can make it another kind of token, such
    as a client's.
    """
    return signed_token(
        signing_key=MCP_SIGNING_KEY,
        **{
            "iss": MCP_ISSUER,
            "sub": f"{MCP_SUBJECT_PREFIX}{account_id}",
            "azp": BROWSER_SIGN_IN_CLIENT_ID,
            "aud": MCP_RESOURCE_URL,
            **claims,
        },
    )


def mcp_application(**service_factories: Any) -> SimpleNamespace:
    """Build the ASGI app around a Flask app that answers any path.

    ``flask_calls`` lists the paths the Flask app answered, and ``runtime``
    is the observability runtime's mock, which records refusal events.
    """
    runtime = Mock()
    runtime.begin_request.return_value = "request-id-0003"
    runtime.response_headers.return_value = {}
    runtime.capture_context.return_value = {}
    flask_calls: list[str] = []
    flask_app = Flask(__name__)

    @flask_app.route(
        "/<path:resource>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"]
    )
    def fallback(resource: str):
        flask_calls.append(resource)
        return jsonify({"source": "flask"})

    dependencies = NativeRouteDependencies(
        readiness_probe=lambda: True,
        gateway_client_factory=lambda: None,
        metadata_reader_factory=lambda: None,
        **service_factories,
    )
    app = create_asgi_app(
        flask_app,
        dependencies=dependencies,
        route_settings=RouteImplementationSettings(
            health=RouteImplementation.FLASK_FALLBACK,
            specification=RouteImplementation.FLASK_FALLBACK,
            metadata=RouteImplementation.FLASK_FALLBACK,
        ),
        observability_runtime=runtime,
    )
    return SimpleNamespace(app=app, flask_calls=flask_calls, runtime=runtime)


def mcp_client(application: SimpleNamespace) -> TestClient:
    """Return a client for the MCP address's host; enter it to run the lifespan."""
    return TestClient(
        application.app,
        base_url=f"https://{MCP_HOST}",
        raise_server_exceptions=False,
    )


def rpc(
    client: TestClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    token: str | None = None,
) -> httpx.Response:
    """Send one JSON-RPC request to the MCP server."""
    headers = dict(PROTOCOL_HEADERS)
    if token is not None:
        headers["Authorization"] = bearer(token)
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    return client.post("/v2/mcp", headers=headers, json=message)


def call_tool(
    client: TestClient,
    name: str,
    arguments: dict[str, Any],
    *,
    token: str | None = None,
) -> dict[str, Any]:
    """Call one tool and return the MCP result: content, isError, structuredContent."""
    response = rpc(
        client,
        "tools/call",
        {"name": name, "arguments": arguments},
        token=mcp_token() if token is None else token,
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def tool_error_text(result: dict[str, Any]) -> str:
    """Return the text of a tool error, asserting that the result is one."""
    assert result["isError"] is True, json.dumps(result)
    return result["content"][0]["text"]


class FakeUserTypes:
    """Answer the user type check as a person of ``user_type`` would get it.

    ``None`` is a person with no stored user, who counts as standard.
    """

    def __init__(self, user_type: UserType | None = UserType.ADMIN) -> None:
        self.user_type = user_type
        self.principals: list[AccountPrincipal] = []

    def require_minimum_user_type(
        self, *, principal: AccountPrincipal, minimum: UserType
    ) -> UserType:
        self.principals.append(principal)
        assert minimum is UserType.ADMIN
        if self.user_type is UserType.ADMIN:
            return self.user_type
        msg = "Only admins can do this"
        raise UserTypeBelowMinimumError(msg)


def user_report_read(**changes: Any) -> UserReportRead:
    """Return a user-report association owned by the test's person."""
    values: dict[str, Any] = {
        "id": UUID("00000000-0000-0000-0000-00000000b001"),
        "country_id": "us",
        "user_id": UUID("00000000-0000-0000-0000-00000000b0aa"),
        "report_id": UUID("00000000-0000-0000-0000-00000000a001"),
        "legacy_report_id": None,
        "name": "Expanded child tax credit",
        "description": None,
        "user_policy_id": None,
        "baseline_user_policy_id": None,
        "source_note": None,
        "provisions": None,
        "validation": None,
        "budget_window_years": None,
        "last_run_at": CREATED_AT,
        "current_run_id": None,
        "owner_chooses_run": False,
        "copied_from_user_report_id": None,
        "archived": False,
        "show_households": False,
        "created_at": CREATED_AT,
        "updated_at": CREATED_AT,
    }
    return UserReportRead(**{**values, **changes})

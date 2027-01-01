"""The MCP server's three routes, served ahead of the native routers and Flask."""

from __future__ import annotations

import pytest

from tests.unit.credential_token_support import bearer, user_token
from tests.unit.v2.mcp_support import (
    GOOGLE_CONNECTED_APPS_FILE_ENV,
    GOOGLE_CONNECTED_APPS_PATH,
    MCP_ISSUER,
    MCP_RESOURCE_URL,
    READ_TOOL_NAMES,
    RESOURCE_METADATA_URL,
    configure_mcp,
    mcp_application,
    mcp_client,
    mcp_token,
    rpc,
)

# The shape of the file Google's Connected Console gives for a domain.
GOOGLE_CONNECTED_APPS_FILE = (
    '{"web_app_verification": {"verification_token": "test-verification-token"}}'
)


@pytest.fixture(autouse=True)
def _mcp_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_mcp(monkeypatch)


def test_request_without_token_names_the_resource_metadata() -> None:
    with mcp_client(mcp_application()) as client:
        response = rpc(client, "tools/list")

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{RESOURCE_METADATA_URL}"' in challenge


def test_resource_metadata_names_the_mcp_tenant() -> None:
    with mcp_client(mcp_application()) as client:
        response = client.get("/.well-known/oauth-protected-resource/v2/mcp")

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == MCP_RESOURCE_URL
    # Clients sign people in through the MCP tenant, never the users' tenant.
    assert metadata["authorization_servers"] == [MCP_ISSUER]


def test_mcp_paths_are_served_before_the_flask_app() -> None:
    application = mcp_application()
    with mcp_client(application) as client:
        unauthenticated = rpc(client, "tools/list")
        metadata = client.get("/.well-known/oauth-protected-resource/v2/mcp")
        google_file = client.get(GOOGLE_CONNECTED_APPS_PATH)

    assert unauthenticated.status_code == 401
    assert metadata.status_code == 200
    assert google_file.status_code == 404
    assert application.flask_calls == []


def test_tool_list_names_the_eight_read_tools() -> None:
    with mcp_client(mcp_application()) as client:
        response = rpc(client, "tools/list", token=mcp_token())

    assert response.status_code == 200, response.text
    tools = response.json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == READ_TOOL_NAMES
    # No read tool picks a .py version: each reads the one API v1 runs.
    for tool in tools:
        assert "policyengine_version" not in tool["inputSchema"]["properties"]
        assert tool["annotations"]["readOnlyHint"] is True


def test_resource_metadata_checks_no_token() -> None:
    # The metadata is public: a token sent with it, here API v1's own, is
    # neither checked nor recorded as refused.
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.get(
            "/.well-known/oauth-protected-resource/v2/mcp",
            headers={"Authorization": bearer(user_token())},
        )

    assert response.status_code == 200
    assert response.json()["resource"] == MCP_RESOURCE_URL
    refusals = [
        recorded_call
        for recorded_call in application.runtime.event.call_args_list
        if recorded_call.args == ("public_api_credential_refused",)
    ]
    assert refusals == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_resource_metadata_refuses_other_methods(method: str) -> None:
    # API v1's caller check leaves this path to the MCP server for every
    # method, so the MCP server answers each one: no request reaches Flask.
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.request(
            method, "/.well-known/oauth-protected-resource/v2/mcp"
        )

    assert response.status_code == 405
    assert application.flask_calls == []


def test_google_connected_apps_file_is_served_as_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(GOOGLE_CONNECTED_APPS_FILE_ENV, GOOGLE_CONNECTED_APPS_FILE)
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.get(GOOGLE_CONNECTED_APPS_PATH, follow_redirects=False)

    # Google asks for 200 and no redirect, with the file exactly as given.
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.text == GOOGLE_CONNECTED_APPS_FILE
    assert "location" not in response.headers
    assert application.flask_calls == []


def test_google_connected_apps_file_answers_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(GOOGLE_CONNECTED_APPS_FILE_ENV, GOOGLE_CONNECTED_APPS_FILE)
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.head(GOOGLE_CONNECTED_APPS_PATH)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    # The headers of the file's GET answer, whose body HEAD leaves out.
    assert response.headers["content-length"] == str(
        len(GOOGLE_CONNECTED_APPS_FILE.encode())
    )
    assert application.flask_calls == []


def test_google_connected_apps_file_is_not_found_when_unset() -> None:
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.get(GOOGLE_CONNECTED_APPS_PATH)

    assert response.status_code == 404
    assert application.flask_calls == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_google_connected_apps_file_refuses_other_methods(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    # API v1's caller check leaves this path to the MCP server for every
    # method, so the MCP server answers each one: no request reaches Flask.
    monkeypatch.setenv(GOOGLE_CONNECTED_APPS_FILE_ENV, GOOGLE_CONNECTED_APPS_FILE)
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.request(method, GOOGLE_CONNECTED_APPS_PATH)

    assert response.status_code == 405
    assert application.flask_calls == []

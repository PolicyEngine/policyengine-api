"""The MCP server's two routes, served ahead of the native routers and Flask."""

from __future__ import annotations

import pytest

from tests.unit.credential_token_support import ISSUER, bearer, user_token
from tests.unit.v2.mcp_support import (
    MCP_RESOURCE_URL,
    READ_TOOL_NAMES,
    RESOURCE_METADATA_URL,
    configure_mcp,
    mcp_application,
    mcp_client,
    mcp_token,
    rpc,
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


def test_resource_metadata_names_the_users_tenant() -> None:
    with mcp_client(mcp_application()) as client:
        response = client.get("/.well-known/oauth-protected-resource/v2/mcp")

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == MCP_RESOURCE_URL
    assert metadata["authorization_servers"] == [ISSUER]


def test_mcp_paths_are_served_before_the_flask_app() -> None:
    application = mcp_application()
    with mcp_client(application) as client:
        unauthenticated = rpc(client, "tools/list")
        metadata = client.get("/.well-known/oauth-protected-resource/v2/mcp")

    assert unauthenticated.status_code == 401
    assert metadata.status_code == 200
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

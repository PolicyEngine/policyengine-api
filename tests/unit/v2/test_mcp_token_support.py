"""Which tokens the MCP server accepts: a person's, for its own address only."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from tests.unit.credential_token_support import (
    EXPIRED,
    SERVER_ISSUER,
    SERVER_SIGNING_KEY,
    USER_SUBJECT,
    signed_token,
    user_token,
)
from tests.unit.v2.mcp_support import (
    MCP_RESOURCE_URL,
    MCP_RESOURCE_URL_ENV,
    PROTOCOL_HEADERS,
    RESOURCE_METADATA_URL,
    configure_mcp,
    mcp_application,
    mcp_client,
    mcp_token,
    rpc,
)

if TYPE_CHECKING:
    from types import SimpleNamespace

    import httpx

REFUSAL_EVENT = "public_api_credential_refused"


@pytest.fixture(autouse=True)
def _mcp_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_mcp(monkeypatch)


def _tool_list(token: str) -> httpx.Response:
    with mcp_client(mcp_application()) as client:
        return rpc(client, "tools/list", token=token)


def _refusals(application: SimpleNamespace) -> list[dict[str, Any]]:
    """Return the keyword arguments of each refusal event the runtime recorded."""
    return [
        recorded_call.kwargs
        for recorded_call in application.runtime.event.call_args_list
        if recorded_call.args == (REFUSAL_EVENT,)
    ]


def _assert_refused_by_the_mcp_server(response: httpx.Response) -> None:
    # The MCP server's refusal names its metadata, where a client finds the
    # tenant to sign in with; API v1's own refusal says only "Bearer".
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert f'resource_metadata="{RESOURCE_METADATA_URL}"' in challenge


def test_api_v1_audience_is_refused() -> None:
    application = mcp_application()
    with mcp_client(application) as client:
        # A token app v3 holds for API v1 itself.
        response = rpc(client, "tools/list", token=user_token())

    _assert_refused_by_the_mcp_server(response)
    refusals = _refusals(application)
    assert len(refusals) == 1
    assert refusals[0]["severity"] == "INFO"
    assert refusals[0]["attributes"]["refusal_reason"] == "invalid_token"
    assert refusals[0]["attributes"]["url.path"] == "/v2/mcp"


def test_client_credentials_token_is_refused() -> None:
    client_token = mcp_token(
        sub="McpProbeClient00000000000000001@clients",
        azp="McpProbeClient00000000000000001",
        gty="client-credentials",
    )

    application = mcp_application()
    with mcp_client(application) as client:
        response = rpc(client, "tools/list", token=client_token)

    _assert_refused_by_the_mcp_server(response)
    # Refused as a client's token, not as an invalid one: it names no person.
    (refusal,) = _refusals(application)
    assert refusal["attributes"]["refusal_reason"] == "client_from_user_issuer"


def test_server_tenant_token_is_refused() -> None:
    server_tenant_token = signed_token(
        signing_key=SERVER_SIGNING_KEY,
        iss=SERVER_ISSUER,
        aud=MCP_RESOURCE_URL,
        sub=USER_SUBJECT,
    )

    _assert_refused_by_the_mcp_server(_tool_list(server_tenant_token))


def test_expired_token_is_refused() -> None:
    _assert_refused_by_the_mcp_server(_tool_list(mcp_token(exp=EXPIRED)))


def test_user_token_for_the_mcp_address_is_accepted() -> None:
    assert _tool_list(mcp_token()).status_code == 200


def test_settings_refuse_an_address_not_ending_in_v2_mcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MCP_RESOURCE_URL_ENV, "https://mcp.example.test/mcp")

    with pytest.raises(RuntimeError, match=MCP_RESOURCE_URL_ENV):
        mcp_application()


def test_token_after_extra_spaces_is_accepted() -> None:
    # RFC 6750 allows more than one space after "Bearer".
    application = mcp_application()
    with mcp_client(application) as client:
        response = client.post(
            "/v2/mcp",
            headers={**PROTOCOL_HEADERS, "Authorization": f"Bearer   {mcp_token()}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )

    assert response.status_code == 200, response.text
    assert _refusals(application) == []

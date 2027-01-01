"""Which tokens the MCP server accepts: the MCP tenant's, for a person, for its address.

The MCP tenant's token names the person by its ``sub``: the tenant's fixed
prefix, then the person's ``sub`` in the users' tenant, which is the account
app v3's tokens name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from policyengine_api.services.v2.identity.types import UserPrincipal
from tests.unit.credential_token_support import (
    BROWSER_SIGN_IN_CLIENT_ID,
    EXPIRED,
    ISSUER,
    SERVER_ISSUER,
    SERVER_SIGNING_KEY,
    USER_SUBJECT,
    signed_token,
    user_token,
)
from tests.unit.v2.mcp_support import (
    GOOGLE_CONNECTED_APPS_FILE_ENV,
    MCP_ISSUER_ENV,
    MCP_RESOURCE_URL,
    MCP_RESOURCE_URL_ENV,
    MCP_SUBJECT_PREFIX,
    PROTOCOL_HEADERS,
    RESOURCE_METADATA_URL,
    FakeUserTypes,
    call_tool,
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
REFUSAL_DETAIL = "mcp.refusal_detail"
# Each MCP tenant token whose sub doesn't name a person's account: the users'
# tenant's own form, another connection's prefix, and the prefix alone.
SUBJECTS_WITHOUT_AN_ACCOUNT = [
    pytest.param(USER_SUBJECT, id="users-tenant-form"),
    pytest.param(f"oauth2|another-connection|{USER_SUBJECT}", id="other-connection"),
    pytest.param(MCP_SUBJECT_PREFIX, id="prefix-alone"),
    pytest.param(f"{MCP_SUBJECT_PREFIX}  ", id="prefix-and-spaces"),
]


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


def test_users_tenant_token_is_refused() -> None:
    # The users' tenant's token, even for the MCP address: only the MCP
    # tenant issues the MCP server's tokens.
    users_tenant_token = signed_token(
        sub=USER_SUBJECT, azp=BROWSER_SIGN_IN_CLIENT_ID, aud=MCP_RESOURCE_URL
    )

    _assert_refused_by_the_mcp_server(_tool_list(users_tenant_token))


@pytest.mark.parametrize("subject", SUBJECTS_WITHOUT_AN_ACCOUNT)
def test_token_whose_subject_lacks_the_prefix_is_refused(subject: str) -> None:
    application = mcp_application()
    with mcp_client(application) as client:
        response = rpc(client, "tools/list", token=mcp_token(sub=subject))

    _assert_refused_by_the_mcp_server(response)
    # Refused for its sub: the token itself is the MCP tenant's, valid and
    # for the MCP address.
    (refusal,) = _refusals(application)
    assert refusal["attributes"][REFUSAL_DETAIL] == "subject"


@pytest.mark.parametrize("subject", SUBJECTS_WITHOUT_AN_ACCOUNT)
def test_subject_refusal_is_logged_with_its_detail(subject: str) -> None:
    subject_refused = mcp_application()
    with mcp_client(subject_refused) as client:
        rpc(client, "tools/list", token=mcp_token(sub=subject))
    expiry_refused = mcp_application()
    with mcp_client(expiry_refused) as client:
        rpc(client, "tools/list", token=mcp_token(exp=EXPIRED))

    (subject_refusal,) = _refusals(subject_refused)
    assert subject_refusal["severity"] == "INFO"
    assert subject_refusal["attributes"]["refusal_reason"] == "invalid_token"
    assert subject_refusal["attributes"][REFUSAL_DETAIL] == "subject"
    assert subject_refusal["attributes"]["url.path"] == "/v2/mcp"
    # Only a refusal for the sub carries the detail.
    (expiry_refusal,) = _refusals(expiry_refused)
    assert expiry_refusal["attributes"]["refusal_reason"] == "invalid_token"
    assert REFUSAL_DETAIL not in expiry_refusal["attributes"]


def test_subject_names_the_stored_user() -> None:
    # A person with no stored user is refused after the account check, so
    # the check's principal is all the tool uses.
    user_types = FakeUserTypes(user_type=None)
    application = mcp_application(v2_user_type_service_factory=lambda: user_types)
    # An email address in the MCP tenant's token is never taken: the stored
    # user keeps the one app v3's token gave it.
    token = mcp_token(email="person@example.test", email_verified=True)
    with mcp_client(application) as client:
        result = call_tool(
            client,
            "search_parameters",
            {"country": "us", "text": "child tax credit"},
            token=token,
        )

    assert result["isError"] is True
    # The pair app v3's token for the same person resolves to: the users'
    # tenant's issuer and the person's sub there.
    assert user_types.principals == [
        UserPrincipal(issuer=ISSUER, subject=USER_SUBJECT, email=None)
    ]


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


@pytest.mark.parametrize(
    "issuer",
    [
        pytest.param(None, id="missing"),
        pytest.param("http://mcp-auth.example.test/", id="not-https"),
        pytest.param(ISSUER, id="the-users-tenant"),
        pytest.param(ISSUER.rstrip("/"), id="the-users-tenant-without-slash"),
        # The server tenant issues only client-credentials tokens.
        pytest.param(SERVER_ISSUER, id="the-server-tenant"),
        pytest.param(f"{SERVER_ISSUER}/", id="the-server-tenant-with-two-slashes"),
    ],
)
def test_settings_require_the_mcp_tenant_issuer(
    monkeypatch: pytest.MonkeyPatch, issuer: str | None
) -> None:
    if issuer is None:
        monkeypatch.delenv(MCP_ISSUER_ENV)
    else:
        monkeypatch.setenv(MCP_ISSUER_ENV, issuer)

    with pytest.raises(RuntimeError, match=MCP_ISSUER_ENV):
        mcp_application()


@pytest.mark.parametrize(
    "file_contents",
    [
        pytest.param('["web_app_verification"]', id="json-list"),
        pytest.param("web_app_verification", id="not-json"),
        pytest.param('{"web_app_verification": "a|b"}', id="holds-separator"),
    ],
)
def test_settings_refuse_a_google_connected_apps_file_that_is_not_a_json_object(
    monkeypatch: pytest.MonkeyPatch, file_contents: str
) -> None:
    monkeypatch.setenv(GOOGLE_CONNECTED_APPS_FILE_ENV, file_contents)

    with pytest.raises(RuntimeError, match=GOOGLE_CONNECTED_APPS_FILE_ENV):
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

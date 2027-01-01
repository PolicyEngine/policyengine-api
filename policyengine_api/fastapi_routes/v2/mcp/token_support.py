"""The MCP server's settings, its token check and the person each tool acts for.

The MCP server accepts only an access token that the MCP tenant
(``PUBLIC_API_MCP_AUTH_ISSUER``), the Auth0 tenant that serves the AI
assistants, issued to a person for the MCP server's own address,
``PUBLIC_API_MCP_RESOURCE_URL``: the token's ``aud``. The MCP specification
forbids a server to accept a token issued for another audience, or to pass
its token on, so API v1's own audience (``PUBLIC_API_AUTH_AUDIENCE``) is
refused here, and the token is never sent anywhere.
:class:`McpTokenVerifier` checks each token with
:func:`~policyengine_api.libs.user_auth.authenticate_bearer`, the check API
v1's caller check uses, with the MCP tenant as the issuer and the MCP address
as the audience.

The MCP tenant signs people in through the users' tenant
(``PUBLIC_API_AUTH_ISSUER``, the issuer app v3's tokens carry), and its user
ID, the token's ``sub``, is its sign-in connection's fixed prefix
(:data:`MCP_TENANT_SUBJECT_PREFIX`) followed by the person's ``sub`` in the
users' tenant. So the person is the users' tenant's issuer and the rest of
``sub``: the pair app v3's token for the same person carries.

Each tool first calls :func:`mcp_admin_principal`, which returns the person
the token names to an admin and refuses everyone else (Anthony, 2026-12-31:
"admins only to begin with"). It reads the person's stored user type and
never provisions a user.

This module never logs a token, subject or email address.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError
from starlette.concurrency import run_in_threadpool

from policyengine_api.data.v2.models import UserType
from policyengine_api.data.v2.settings import V2ConfigurationError
from policyengine_api.fastapi_routes.dependencies import (
    _default_v2_user_type_service_factory,
)
from policyengine_api.libs.app_links import (
    POLICYENGINE_APP_URL_ENV,
    AppUrlConfigurationError,
    load_app_url,
)
from policyengine_api.libs.server_credentials import (
    PUBLIC_API_SERVER_AUTH_ISSUER_ENV,
    RefusalReason,
)
from policyengine_api.libs.user_auth import (
    PUBLIC_API_AUTH_ISSUER_ENV,
    InvalidBearerTokenError,
    MissingBearerTokenError,
    PrincipalKind,
    UserAuthConfigurationError,
    UserAuthSettings,
    UserAuthUnavailableError,
    _normalized_issuer,
    authenticate_bearer,
    load_user_auth_settings,
    validate_issuer_url,
)
from policyengine_api.request_caller import (
    MCP_PATH,
    REFUSAL_EVENT,
    UNAVAILABLE_EVENT,
)
from policyengine_api.request_context import current_request_id
from policyengine_api.services.v2.identity.types import UserPrincipal
from policyengine_api.services.v2.user_types.validators import (
    UserTypeBelowMinimumError,
    UserTypeCheckUnavailableError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from policyengine_observability import (  # type: ignore[import-untyped]  # policyengine-observability ships no type information
        ObservabilityRuntime,
    )

    from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies

PUBLIC_API_MCP_RESOURCE_URL_ENV = "PUBLIC_API_MCP_RESOURCE_URL"
PUBLIC_API_MCP_AUTH_ISSUER_ENV = "PUBLIC_API_MCP_AUTH_ISSUER"
PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE_ENV = "PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE"
# The start of every MCP tenant user's ID: ``oauth2|`` and the name of the
# tenant's one sign-in connection, the custom social connection to the users'
# tenant, then ``|``. Both MCP tenants name that connection alike, so it is the
# same in staging and production. What follows is the person's users' tenant
# ``sub``, which the connection's profile script returns as ``user_id``.
MCP_TENANT_SUBJECT_PREFIX = "oauth2|policyengine-users|"
# The separator the deploy script joins its settings with
# (``deploy_cloud_run_candidate.sh``), which no setting's value may hold.
DEPLOY_SETTINGS_SEPARATOR = "|"
# The log attribute that says why a valid token was refused, when it was for
# its ``sub``; no other refusal carries it.
REFUSAL_DETAIL_ATTRIBUTE = "mcp.refusal_detail"
SUBJECT_REFUSAL_DETAIL = "subject"
MCP_ADMINS_ONLY_MESSAGE = "Only admins can use this server for now"
MCP_ACCOUNT_UNAVAILABLE_MESSAGE = (
    "Your PolicyEngine account can't be checked now; try again later"
)
MCP_SIGN_IN_REQUIRED_MESSAGE = "Sign in to PolicyEngine to use this server"
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class McpConfigurationError(RuntimeError):
    """Raised when the MCP server's settings are unusable."""


@dataclass(frozen=True)
class McpSettings:
    """The MCP server's validated settings.

    ``resource_url`` is the MCP server's address, which is also the audience
    its tokens carry. ``issuer`` is the users' Auth0 tenant, ending in a
    slash, as ``load_user_auth_settings`` reads it: the issuer of the
    principal each tool acts for. ``mcp_issuer`` is the MCP tenant, ending in
    a slash, which issues the tokens and which the metadata names.
    ``subject_prefix`` starts every accepted token's ``sub``. ``app_url`` is
    the app's address the tools' links point into, without a trailing slash.
    ``google_connected_apps_file`` is the domain check file Google's
    Connected Apps platform reads, or None where none is set.
    """

    resource_url: str
    issuer: str
    mcp_issuer: str
    app_url: str
    subject_prefix: str = MCP_TENANT_SUBJECT_PREFIX
    google_connected_apps_file: str | None = None

    @property
    def host(self) -> str:
        """The MCP address's host, with its port when it names one."""
        return urlsplit(self.resource_url).netloc

    @property
    def origin(self) -> str:
        """The MCP address's scheme and host, as a browser sends ``Origin``."""
        parts = urlsplit(self.resource_url)
        return f"{parts.scheme}://{parts.netloc}"


def checked_resource_url(value: str) -> str:
    """Return the MCP address, or raise unless it is fit to be one.

    It is an ``https`` address (``http`` only for localhost) whose path is
    ``/v2/mcp``, the path API v1 serves the MCP server at, with no
    credentials, query or fragment. Error messages never repeat the value.
    """
    parts = urlsplit(value)
    local = parts.scheme == "http" and parts.hostname in LOCAL_HOSTS
    if (
        not parts.hostname
        or not (parts.scheme == "https" or local)
        or parts.username is not None
        or parts.password is not None
    ):
        msg = (
            f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} must be an https address "
            "without credentials (http only for localhost)"
        )
        raise McpConfigurationError(msg)
    # urlsplit drops an empty query or fragment, so look for "?" and "#" too.
    if parts.path != MCP_PATH or "?" in value or "#" in value:
        msg = (
            f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} must end in {MCP_PATH}, with no "
            "query or fragment"
        )
        raise McpConfigurationError(msg)
    return value


def checked_mcp_issuer(value: str, users_issuer: str, server_issuer: str) -> str:
    """Return the MCP tenant's issuer, ending in a slash, or raise.

    It is checked as ``load_user_auth_settings`` checks the users' issuer,
    and must differ from it, because the MCP server accepts no token of the
    users' tenant, and from the server tenant's, which issues only
    client-credentials tokens. Each is compared after every trailing slash
    is removed. Error messages never repeat the value.
    """
    if not value:
        msg = (
            f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} requires "
            f"{PUBLIC_API_MCP_AUTH_ISSUER_ENV}"
        )
        raise McpConfigurationError(msg)
    issuer = _normalized_issuer(value)
    try:
        validate_issuer_url(issuer, PUBLIC_API_MCP_AUTH_ISSUER_ENV)
    except UserAuthConfigurationError as error:
        raise McpConfigurationError(str(error)) from error
    for other_issuer, other_setting in (
        (users_issuer, PUBLIC_API_AUTH_ISSUER_ENV),
        (server_issuer, PUBLIC_API_SERVER_AUTH_ISSUER_ENV),
    ):
        if other_issuer and issuer == _normalized_issuer(other_issuer):
            msg = f"{PUBLIC_API_MCP_AUTH_ISSUER_ENV} must differ from {other_setting}"
            raise McpConfigurationError(msg)
    return issuer


def checked_google_connected_apps_file(value: str) -> str | None:
    """Return Google's domain check file, None when unset, or raise.

    Google reads it as JSON, so it must be one JSON object; it must not hold
    the separator the deploy script joins its settings with. It is returned
    unchanged, as Google's Connected Console gave it. Error messages never
    repeat the value.
    """
    if not value.strip():
        return None
    msg = (
        f"{PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE_ENV} must be a JSON object "
        f"without {DEPLOY_SETTINGS_SEPARATOR}"
    )
    if DEPLOY_SETTINGS_SEPARATOR in value:
        raise McpConfigurationError(msg)
    try:
        contents = json.loads(value)
    except ValueError as error:
        raise McpConfigurationError(msg) from error
    if not isinstance(contents, dict):
        raise McpConfigurationError(msg)
    return value


def load_mcp_settings(environ: Mapping[str, str] | None = None) -> McpSettings | None:
    """Return the MCP server's settings, or None when it isn't configured.

    ``PUBLIC_API_MCP_RESOURCE_URL`` turns the server on; every deployment
    that signs users in sets it (``validate_cloud_run_deploy_env.sh``). It
    then needs the users' issuer, read as ``load_user_auth_settings`` reads
    it, the MCP tenant's issuer, which must differ from the users' and the
    server tenant's, and the app's address; without any of them, or with an
    unusable value, it raises, as it does for an unusable Google domain check
    file.
    """
    values = os.environ if environ is None else environ
    resource_url = values.get(PUBLIC_API_MCP_RESOURCE_URL_ENV, "").strip()
    if not resource_url:
        return None
    resource_url = checked_resource_url(resource_url)
    try:
        issuer = load_user_auth_settings(values).issuer
        app_url = load_app_url(values)
    except (UserAuthConfigurationError, AppUrlConfigurationError) as error:
        raise McpConfigurationError(str(error)) from error
    if not issuer:
        msg = f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} requires {PUBLIC_API_AUTH_ISSUER_ENV}"
        raise McpConfigurationError(msg)
    mcp_issuer = checked_mcp_issuer(
        values.get(PUBLIC_API_MCP_AUTH_ISSUER_ENV, "").strip(),
        issuer,
        values.get(PUBLIC_API_SERVER_AUTH_ISSUER_ENV, "").strip(),
    )
    if app_url is None:
        msg = f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} requires {POLICYENGINE_APP_URL_ENV}"
        raise McpConfigurationError(msg)
    return McpSettings(
        resource_url=resource_url,
        issuer=issuer,
        mcp_issuer=mcp_issuer,
        app_url=app_url,
        google_connected_apps_file=checked_google_connected_apps_file(
            values.get(PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE_ENV, "")
        ),
    )


def _verified_claims(token: str) -> Mapping[str, Any]:
    """Return the claims of a token :func:`authenticate_bearer` just accepted.

    That check verified this same token's signature, issuer, audience and
    expiry, so its claims are read here without checking them again. Call it
    for no other token.
    """
    return jwt.decode(token, options={"verify_signature": False})


def _scopes(claims: Mapping[str, Any]) -> list[str]:
    scope = claims.get("scope")
    return scope.split() if isinstance(scope, str) else []


class McpTokenVerifier:
    """Accept only a person's token from the MCP tenant for the MCP address.

    The MCP SDK calls :meth:`verify_token` for each request to the MCP
    server; ``None`` refuses the token, which the SDK answers with 401 and
    the address of the protected resource metadata. A refusal is recorded as
    the caller check records one: the runtime event
    ``public_api_credential_refused`` at INFO, with its reason and the path,
    or ``public_api_credential_check_unavailable`` at WARNING when the
    signing keys can't be fetched. A valid token whose ``sub`` names no
    account is refused with reason ``invalid_token`` and the attribute
    ``mcp.refusal_detail`` ``subject``.
    """

    def __init__(self, settings: McpSettings, runtime: ObservabilityRuntime) -> None:
        """Check tokens against ``settings``, recording refusals in ``runtime``."""
        self._auth_settings = UserAuthSettings(
            required=True, issuer=settings.mcp_issuer, audience=settings.resource_url
        )
        self._account_issuer = settings.issuer
        self._subject_prefix = settings.subject_prefix
        self._resource_url = settings.resource_url
        self._runtime = runtime

    async def verify_token(self, token: str) -> AccessToken | None:
        """Return the person's access token, or None to refuse it.

        Fetching the signing keys blocks, so the check runs in a worker thread.
        """
        return await run_in_threadpool(self._verify, token)

    def _verify(self, header_value: str) -> AccessToken | None:
        # The SDK passes what follows "Bearer ", which keeps any further
        # spaces; RFC 6750 allows them, and authenticate_bearer strips them.
        token = header_value.strip()
        try:
            principal = authenticate_bearer(f"Bearer {token}", self._auth_settings)
        except (MissingBearerTokenError, InvalidBearerTokenError):
            self._record_refusal(RefusalReason.FAILED_VALIDATION)
            return None
        except UserAuthUnavailableError as error:
            self._record(
                UNAVAILABLE_EVENT, "WARNING", {"error_type": type(error).__name__}
            )
            return None
        if principal.kind is PrincipalKind.CLIENT:
            # A client-credentials token names no person to act for.
            self._record_refusal(RefusalReason.CLIENT_FROM_USER_ISSUER)
            return None
        account_id = self._account_id(principal.subject)
        if account_id is None:
            self._record_refusal(
                RefusalReason.FAILED_VALIDATION, detail=SUBJECT_REFUSAL_DETAIL
            )
            return None
        claims = _verified_claims(token)
        client_id = claims.get("azp")
        expires_at = claims.get("exp")
        return AccessToken(
            token=token,
            client_id=client_id if isinstance(client_id, str) else "",
            scopes=_scopes(claims),
            expires_at=expires_at if isinstance(expires_at, int) else None,
            # authenticate_bearer checked that this is the token's audience.
            resource=self._resource_url,
            # The person's account: the users' tenant's issuer and their sub
            # there. No email address is taken from the MCP tenant's token.
            subject=account_id,
            claims={"iss": self._account_issuer},
        )

    def _account_id(self, subject: str) -> str | None:
        """Return the person's users' tenant ``sub`` that follows the prefix.

        None when ``subject`` doesn't start with the prefix, or has nothing
        after it.
        """
        if not subject.startswith(self._subject_prefix):
            return None
        account_id = subject.removeprefix(self._subject_prefix)
        return account_id if account_id.strip() else None

    def _record_refusal(
        self, reason: RefusalReason, *, detail: str | None = None
    ) -> None:
        attributes = {"refusal_reason": reason.value}
        if detail is not None:
            attributes[REFUSAL_DETAIL_ATTRIBUTE] = detail
        self._record(REFUSAL_EVENT, "INFO", attributes)

    def _record(self, name: str, severity: str, attributes: dict[str, str]) -> None:
        """Record one runtime event; recording never fails the request."""
        attributes = {**attributes, "url.path": MCP_PATH}
        request_id = current_request_id()
        if request_id is not None:
            attributes["request.id"] = request_id
        # Telemetry must never fail the request.
        with contextlib.suppress(Exception):
            self._runtime.event(name, severity=severity, attributes=attributes)


def mcp_user_principal() -> UserPrincipal:
    """Return the person the request's verified token names.

    The users' tenant's issuer and the person's ``sub`` there, which
    :class:`McpTokenVerifier` took from the token: the principal
    ``authenticate_user_request`` builds from app v3's token for the same
    person. It carries no email address, so a stored one stays as it is.
    Raise the tool error asking to sign in when the request carries no
    verified token, which the SDK's own check rules out.
    """
    token = get_access_token()
    claims = {} if token is None else (token.claims or {})
    issuer = claims.get("iss")
    if token is None or token.subject is None or not isinstance(issuer, str):
        raise ToolError(MCP_SIGN_IN_REQUIRED_MESSAGE)
    return UserPrincipal(issuer=issuer, subject=token.subject, email=None)


def mcp_admin_principal(dependencies: NativeRouteDependencies) -> UserPrincipal:
    """Return the request's person if their stored user type is admin.

    Anyone else gets the tool error :data:`MCP_ADMINS_ONLY_MESSAGE`: a
    ``standard`` or ``author`` user, and a person who has never used app v3,
    who has no stored user and counts as ``standard``. The check reads the
    stored type and never provisions a user. When it can't read it, the tool
    error says the account can't be checked now. Call it from a worker
    thread: the check reads the database.
    """
    principal = mcp_user_principal()
    factory = (
        dependencies.v2_user_type_service_factory
        or _default_v2_user_type_service_factory
    )
    try:
        factory().require_minimum_user_type(principal=principal, minimum=UserType.ADMIN)
    except UserTypeBelowMinimumError as error:
        raise ToolError(MCP_ADMINS_ONLY_MESSAGE) from error
    except (UserTypeCheckUnavailableError, V2ConfigurationError) as error:
        # The service reports a database it can't read as unavailable.
        raise ToolError(MCP_ACCOUNT_UNAVAILABLE_MESSAGE) from error
    return principal

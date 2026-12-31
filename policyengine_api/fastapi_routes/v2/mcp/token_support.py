"""The MCP server's settings, its token check and the person each tool acts for.

The MCP server accepts only an access token that the users' Auth0 tenant
(``PUBLIC_API_AUTH_ISSUER``, the issuer app v3's tokens carry) issued to a
person for the MCP server's own address, ``PUBLIC_API_MCP_RESOURCE_URL``: the
token's ``aud``. The MCP specification forbids a server to accept a token
issued for another audience, or to pass its token on, so API v1's own
audience (``PUBLIC_API_AUTH_AUDIENCE``) is refused here, and the token is
never sent anywhere. :class:`McpTokenVerifier` checks each token with
:func:`~policyengine_api.libs.user_auth.authenticate_bearer`, the check API
v1's caller check uses, with the MCP address as the audience.

Each tool first calls :func:`mcp_admin_principal`, which returns the person
the token names to an admin and refuses everyone else (Anthony, 2026-12-31:
"admins only to begin with"). It reads the person's stored user type and
never provisions a user.

This module never logs a token, subject or email address.
"""

from __future__ import annotations

import contextlib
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
from policyengine_api.libs.server_credentials import RefusalReason
from policyengine_api.libs.user_auth import (
    PUBLIC_API_AUTH_ISSUER_ENV,
    InvalidBearerTokenError,
    MissingBearerTokenError,
    PrincipalKind,
    UserAuthConfigurationError,
    UserAuthSettings,
    UserAuthUnavailableError,
    authenticate_bearer,
    load_user_auth_settings,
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
    its tokens carry; ``issuer`` is the users' Auth0 tenant, ending in a
    slash, as ``load_user_auth_settings`` reads it; ``app_url`` is the app's
    address the tools' links point into, without a trailing slash.
    """

    resource_url: str
    issuer: str
    app_url: str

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


def load_mcp_settings(environ: Mapping[str, str] | None = None) -> McpSettings | None:
    """Return the MCP server's settings, or None when it isn't configured.

    ``PUBLIC_API_MCP_RESOURCE_URL`` turns the server on; every deployment sets
    it (``validate_cloud_run_deploy_env.sh``). It then needs the users'
    issuer, read as ``load_user_auth_settings`` reads it, and the app's
    address; without either, or with an unusable value, it raises.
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
    if app_url is None:
        msg = f"{PUBLIC_API_MCP_RESOURCE_URL_ENV} requires {POLICYENGINE_APP_URL_ENV}"
        raise McpConfigurationError(msg)
    return McpSettings(resource_url=resource_url, issuer=issuer, app_url=app_url)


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
    """Accept only a person's token from the users' tenant for the MCP address.

    The MCP SDK calls :meth:`verify_token` for each request to the MCP
    server; ``None`` refuses the token, which the SDK answers with 401 and
    the address of the protected resource metadata. A refusal is recorded as
    the caller check records one: the runtime event
    ``public_api_credential_refused`` at INFO, with its reason and the path,
    or ``public_api_credential_check_unavailable`` at WARNING when the
    signing keys can't be fetched.
    """

    def __init__(self, settings: McpSettings, runtime: ObservabilityRuntime) -> None:
        """Check tokens against ``settings``, recording refusals in ``runtime``."""
        self._auth_settings = UserAuthSettings(
            required=True, issuer=settings.issuer, audience=settings.resource_url
        )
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
        claims = _verified_claims(token)
        client_id = claims.get("azp")
        expires_at = claims.get("exp")
        identity_claims: dict[str, Any] = {"iss": principal.issuer}
        if principal.email is not None:
            identity_claims["email"] = principal.email
        return AccessToken(
            token=token,
            client_id=client_id if isinstance(client_id, str) else "",
            scopes=_scopes(claims),
            expires_at=expires_at if isinstance(expires_at, int) else None,
            # authenticate_bearer checked that this is the token's audience.
            resource=self._resource_url,
            subject=principal.subject,
            claims=identity_claims,
        )

    def _record_refusal(self, reason: RefusalReason) -> None:
        self._record(REFUSAL_EVENT, "INFO", {"refusal_reason": reason.value})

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

    Built as ``authenticate_user_request`` builds API v1's principal: the
    token's issuer and subject, and its email only when verified. Raise the
    tool error asking to sign in when the request carries no verified token,
    which the SDK's own check rules out.
    """
    token = get_access_token()
    claims = {} if token is None else (token.claims or {})
    issuer = claims.get("iss")
    email = claims.get("email")
    if token is None or token.subject is None or not isinstance(issuer, str):
        raise ToolError(MCP_SIGN_IN_REQUIRED_MESSAGE)
    return UserPrincipal(
        issuer=issuer,
        subject=token.subject,
        email=email if isinstance(email, str) else None,
    )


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

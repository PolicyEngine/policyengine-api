"""Inbound bearer-token authentication for the Public API.

User-owned routes authenticate signed-in users with it, and
:mod:`policyengine_api.libs.server_credentials` uses it to check the server
credentials of PolicyEngine's own servers.

The Public API accepts RS256 access tokens for the Public API resource
server from two Auth0 tenants: signed-in users' tokens from the tenant in
``PUBLIC_API_AUTH_ISSUER``, and server tokens from the Public API's own
tenant, which :mod:`policyengine_api.libs.server_credentials` names. Each is
verified against its own tenant's settings. The decoder is ported from the
Simulation Entrypoint (``policyengine_simulation_entry.auth``): the JWKS is
fetched from ``{issuer}.well-known/jwks.json`` and ``iss``/``aud`` are
verified. Machine-to-machine tokens (``…@clients`` subjects) are classified
as client principals so user routes can refuse them.

A signed-out browser instead sends ``PolicyEngine-Unauthenticated-User``: a
random UUID it generates once and keeps. That UUID is a bearer credential for
the browser's unauthenticated user; it needs no Auth0 configuration.

A credentialed server (see :mod:`policyengine_api.libs.server_credentials`)
sends its own token in ``Authorization``, so it forwards a signed-in user's
token in ``PolicyEngine-User-Authorization`` instead, and a signed-out
browser's UUID in the same unauthenticated-user header.

This module never logs a token, subject, email address, or browser UUID.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlparse
from uuid import UUID

import jwt

if TYPE_CHECKING:
    from collections.abc import Mapping

PUBLIC_API_AUTH_REQUIRED_ENV = "PUBLIC_API_AUTH_REQUIRED"
PUBLIC_API_AUTH_ISSUER_ENV = "PUBLIC_API_AUTH_ISSUER"
PUBLIC_API_AUTH_AUDIENCE_ENV = "PUBLIC_API_AUTH_AUDIENCE"
PUBLIC_API_AUTH_ENV_VARS = (
    PUBLIC_API_AUTH_REQUIRED_ENV,
    PUBLIC_API_AUTH_ISSUER_ENV,
    PUBLIC_API_AUTH_AUDIENCE_ENV,
)

UNAUTHENTICATED_USER_HEADER = "PolicyEngine-Unauthenticated-User"
# A credentialed server, whose own token is in Authorization, forwards the
# signed-in user it acts for here, as "Bearer <user access token>".
FORWARDED_USER_AUTHORIZATION_HEADER = "PolicyEngine-User-Authorization"
# The canonical lowercase, hyphenated form that crypto.randomUUID() produces.
CANONICAL_UUID_PATTERN = (
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

CLIENT_SUBJECT_SUFFIX = "@clients"
CLIENT_CREDENTIALS_GRANT = "client-credentials"
TOKEN_ALGORITHMS = ("RS256",)
REQUIRED_TOKEN_CLAIMS = ("exp", "iss", "aud", "sub")
MAXIMUM_EMAIL_LENGTH = 320
JWKS_TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


class UserAuthConfigurationError(RuntimeError):
    """Raised when the inbound user-authentication settings are unsafe."""


class UserAuthError(Exception):
    """Base class for a request that cannot be authenticated."""


class MissingBearerTokenError(UserAuthError):
    """Raised when a request carries no bearer access token."""


class InvalidBearerTokenError(UserAuthError):
    """Raised when a bearer token fails signature or claim validation."""


class UserAuthUnavailableError(UserAuthError):
    """Raised when authentication cannot be performed by this deployment."""


class InvalidUnauthenticatedUserError(UserAuthError):
    """Raised when the unauthenticated-user header is not a canonical UUID."""


class PrincipalKind(StrEnum):
    """Whether a token was issued to a person or to a machine-to-machine client.

    User routes refuse client principals.
    """

    USER = "user"
    CLIENT = "client"


@dataclass(frozen=True)
class UserAuthSettings:
    """Validated inbound authentication settings."""

    required: bool
    issuer: str
    audience: str

    @property
    def configured(self) -> bool:
        """Whether an issuer and audience are set, so bearer tokens can be checked."""
        return bool(self.issuer and self.audience)


@dataclass(frozen=True)
class VerifiedPrincipal:
    """Identity asserted by one validated access token.

    ``permissions`` are the permissions the token grants (:func:`token_permissions`).
    """

    issuer: str
    subject: str
    kind: PrincipalKind
    email: str | None = None
    permissions: frozenset[str] = frozenset()


class TokenDecoder(Protocol):
    """Verify an access token and return its claims; tests inject a fake."""

    def decode(self, token: str) -> Mapping[str, Any]:
        """Return the claims of a valid token, or raise a PyJWT error."""
        ...


def _normalized_issuer(value: str) -> str:
    return f"{value.rstrip('/')}/" if value else ""


def validate_issuer_url(value: str, setting_name: str) -> None:
    """Raise unless ``value`` is an absolute HTTPS URL fit to be a token issuer."""
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        msg = (
            f"{setting_name} must be an absolute HTTPS URL without "
            "credentials, parameters, a query string, or a fragment"
        )
        raise UserAuthConfigurationError(msg)


def load_user_auth_settings(
    environ: Mapping[str, str] | None = None,
) -> UserAuthSettings:
    """Load and validate the inbound user-authentication configuration."""
    values = os.environ if environ is None else environ
    required_value = values.get(PUBLIC_API_AUTH_REQUIRED_ENV, "").strip()
    if required_value not in {"", "0", "1"}:
        msg = f"{PUBLIC_API_AUTH_REQUIRED_ENV} must be 0 or 1"
        raise UserAuthConfigurationError(msg)
    required = required_value == "1"
    issuer = _normalized_issuer(values.get(PUBLIC_API_AUTH_ISSUER_ENV, "").strip())
    audience = values.get(PUBLIC_API_AUTH_AUDIENCE_ENV, "").strip()
    if bool(issuer) != bool(audience):
        msg = (
            f"Set both {PUBLIC_API_AUTH_ISSUER_ENV} and "
            f"{PUBLIC_API_AUTH_AUDIENCE_ENV}, or neither"
        )
        raise UserAuthConfigurationError(msg)
    if required and not issuer:
        msg = (
            f"{PUBLIC_API_AUTH_REQUIRED_ENV}=1 requires "
            f"{PUBLIC_API_AUTH_ISSUER_ENV} and {PUBLIC_API_AUTH_AUDIENCE_ENV}"
        )
        raise UserAuthConfigurationError(msg)
    if issuer:
        validate_issuer_url(issuer, PUBLIC_API_AUTH_ISSUER_ENV)
    return UserAuthSettings(required=required, issuer=issuer, audience=audience)


class JWTDecoder:
    """Validate Auth0 RS256 access tokens without database dependencies."""

    def __init__(
        self,
        issuer: str,
        audience: str,
        *,
        jwks_client: jwt.PyJWKClient | None = None,
    ) -> None:
        """Accept tokens from ``issuer`` for ``audience``.

        Without ``jwks_client``, signing keys are fetched from the issuer's
        ``.well-known/jwks.json`` and cached by key ID.
        """
        self.issuer = issuer
        self.audience = audience
        self.jwks_client = jwks_client or jwt.PyJWKClient(
            f"{issuer}.well-known/jwks.json",
            cache_keys=True,
            timeout=JWKS_TIMEOUT_SECONDS,
        )

    def decode(self, token: str) -> Mapping[str, Any]:
        """Verify the signature, issuer, audience and required claims; return claims.

        Raise ``jwt.PyJWKClientConnectionError``, or an ``OSError`` that urllib
        leaves unwrapped, when the signing keys cannot be fetched, and another
        ``jwt.PyJWTError`` when the token is invalid.
        """
        signing_key = self.jwks_client.get_signing_key_from_jwt(token).key
        return jwt.decode(
            token,
            signing_key,
            algorithms=list(TOKEN_ALGORITHMS),
            audience=self.audience,
            issuer=self.issuer,
            options={"require": list(REQUIRED_TOKEN_CLAIMS)},
        )


@lru_cache(maxsize=8)
def _decoder(issuer: str, audience: str) -> JWTDecoder:
    return JWTDecoder(issuer=issuer, audience=audience)


def reset_decoder_cache() -> None:
    """Clear cached decoders for tests and signing-key or tenant rotations."""
    _decoder.cache_clear()


def bearer_token(authorization: str | None) -> str:
    """Return the credentials of an ``Authorization: Bearer`` header."""
    if not authorization:
        msg = "a bearer access token is required"
        raise MissingBearerTokenError(msg)
    scheme, _, credentials = authorization.strip().partition(" ")
    credentials = credentials.strip()
    if scheme.lower() != "bearer" or not credentials:
        msg = "a bearer access token is required"
        raise MissingBearerTokenError(msg)
    return credentials


def unauthenticated_user_id(value: str) -> UUID:
    """Return the browser UUID carried by the unauthenticated-user header."""
    if re.fullmatch(CANONICAL_UUID_PATTERN, value) is None:
        msg = f"{UNAUTHENTICATED_USER_HEADER} must be a canonical UUID"
        raise InvalidUnauthenticatedUserError(msg)
    return UUID(value)


def _verified_email(claims: Mapping[str, Any]) -> str | None:
    email = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(email, str):
        return None
    email = email.strip()
    if not email or len(email) > MAXIMUM_EMAIL_LENGTH:
        return None
    return email


def token_permissions(
    claims: Mapping[str, Any], *, client_credentials: bool
) -> frozenset[str]:
    """Return the permissions an already-validated token grants.

    The ``permissions`` claim, a list Auth0 adds when the API's "Add
    Permissions in the Access Token" setting is on, counts for every token.
    The ``scope`` claim, separated by spaces, counts only for a
    client-credentials token, whose scopes are its client's grant: unless
    RBAC is on for the API, Auth0 copies whatever API scopes a user's
    application requested into a user token's ``scope``, so there it proves
    nothing. A claim of another shape grants nothing. The simulation
    service's ``granted_permissions`` reads tokens the same way.
    """
    permissions: set[str] = set()
    scope = claims.get("scope")
    if client_credentials and isinstance(scope, str):
        permissions.update(scope.split())
    listed = claims.get("permissions")
    if isinstance(listed, list):
        permissions.update(
            permission for permission in listed if isinstance(permission, str)
        )
    return frozenset(permissions)


def classify_principal(claims: Mapping[str, Any]) -> VerifiedPrincipal:
    """Build a principal from already-validated token claims."""
    subject = claims.get("sub")
    issuer = claims.get("iss")
    if not isinstance(subject, str) or not subject.strip():
        msg = "the access token has no subject"
        raise InvalidBearerTokenError(msg)
    if not isinstance(issuer, str) or not issuer:
        msg = "the access token has no issuer"
        raise InvalidBearerTokenError(msg)
    is_client = (
        subject.endswith(CLIENT_SUBJECT_SUFFIX)
        or claims.get("gty") == CLIENT_CREDENTIALS_GRANT
    )
    return VerifiedPrincipal(
        issuer=issuer,
        subject=subject,
        kind=PrincipalKind.CLIENT if is_client else PrincipalKind.USER,
        email=None if is_client else _verified_email(claims),
        permissions=token_permissions(claims, client_credentials=is_client),
    )


def authenticate_bearer(
    authorization: str | None,
    settings: UserAuthSettings,
    *,
    decoder: TokenDecoder | None = None,
) -> VerifiedPrincipal:
    """Validate one Authorization header and classify its principal."""
    token = bearer_token(authorization)
    if not settings.configured:
        msg = "user authentication is not configured"
        raise UserAuthUnavailableError(msg)
    selected_decoder = decoder or _decoder(settings.issuer, settings.audience)
    try:
        claims = selected_decoder.decode(token)
    # urllib leaves errors raised while reading the JWKS response unwrapped (a
    # reset connection, a TLS error), and PyJWT converts only some of them to
    # PyJWKClientConnectionError; either way the keys could not be fetched.
    except (jwt.PyJWKClientConnectionError, OSError) as error:
        logger.warning(
            "public_api_user_auth_unavailable",
            extra={"policyengine_attributes": {"error_type": type(error).__name__}},
        )
        msg = "the signing keys could not be retrieved"
        raise UserAuthUnavailableError(msg) from error
    except (jwt.PyJWTError, ValueError) as error:
        logger.info(
            "public_api_user_auth_rejected",
            extra={"policyengine_attributes": {"error_type": type(error).__name__}},
        )
        msg = "the bearer access token is invalid"
        raise InvalidBearerTokenError(msg) from error
    if claims.get("iss") != settings.issuer:
        msg = "the bearer access token is invalid"
        raise InvalidBearerTokenError(msg)
    return classify_principal(claims)

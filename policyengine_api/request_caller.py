"""The caller of each request, checked before route matching.

The ASGI shell (:mod:`policyengine_api.asgi_factory`) awaits
:func:`check_request_caller` for every request to a Flask or native route,
before routing. A request whose ``Authorization`` header is not a valid
credential gets :func:`authentication_required_response` there, and the route
never runs. Otherwise the shell binds the caller with
:func:`bind_request_caller`; Flask routes read it with
:func:`current_request_caller` from the context that the WSGI adapter copies
into their thread.

Both frameworks add :func:`caller_attributes` to the request's observability
record: ``caller.kind`` (``none``, ``server`` or ``user``) and, for a server,
``caller.client_id`` and the dashboard it names in ``PolicyEngine-Dashboard``,
``caller.dashboard``. While enforcement is off, a request without a
credential is served as before and records nothing of its own; its record
carries ``caller.kind=none``.

Each refusal is a runtime event at INFO, ``public_api_credential_refused``,
with its reason, the method, the routed path and the request ID the
response returns, never the header. A refused request to a Flask route never
reaches Flask, so this event is its only record. A token that cannot be
checked, or an unreadable enforcement setting, is a WARNING event,
``public_api_credential_check_unavailable``, with the same method, path and
request ID. They are runtime
events rather than standard-library log records because the deployed process
leaves the root logger at WARNING, which drops INFO records.

With enforcement on (``PUBLIC_API_SERVER_CREDENTIAL_REQUIRED=1``), every
request that is not from a server is refused here too, before route
matching, so ``/`` and unknown paths are refused as well, unless
:func:`is_public_request`: ``GET`` and ``HEAD /health``, ``GET
/v2/openapi.json`` and CORS preflights. They are exempted here, not only at
the load balancer, because Cloud Run's startup probe calls ``/health`` on the
container directly. Each such refusal is the same INFO event, with
``refusal_reason=credential_required`` and the caller's kind.

Where the app serves the MCP server, its three paths (:data:`MCP_PATHS`)
are public too, for every method, and their ``Authorization`` is not checked
here, with enforcement on or off: :func:`check_request_caller` returns the
caller with no credential for them, unless the request repeats
``Authorization``. Where it doesn't, they are ordinary paths. The MCP
server's tokens come from the MCP tenant (``PUBLIC_API_MCP_AUTH_ISSUER``),
for the MCP server's own address, never API v1's
(``PUBLIC_API_AUTH_AUDIENCE``), so this check would refuse every one; the MCP
server checks them itself (:mod:`policyengine_api.fastapi_routes.v2.mcp`).
"""

from __future__ import annotations

import contextlib
import re
from contextvars import ContextVar, Token
from dataclasses import replace
from typing import TYPE_CHECKING

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from policyengine_api.libs.server_credentials import (
    HTTP_WHITESPACE,
    NO_CREDENTIAL,
    CallerKind,
    CredentialCheckUnavailableError,
    CredentialRefusedError,
    RefusalReason,
    RequestCaller,
    identify_caller,
    load_server_credential_requirement,
    load_server_issuer,
)
from policyengine_api.libs.user_auth import (
    UserAuthConfigurationError,
    load_user_auth_settings,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from policyengine_observability import ObservabilityRuntime
    from starlette.requests import Request

AUTHORIZATION_HEADER = "authorization"
CALLER_KIND_ATTRIBUTE = "caller.kind"
CALLER_CLIENT_ID_ATTRIBUTE = "caller.client_id"
CALLER_DASHBOARD_ATTRIBUTE = "caller.dashboard"
# The dashboard whose page a server's request is for. The website sends it,
# from its own list of dashboards (policyengine-app-v2's
# website/src/lib/dashboardApi/dashboardName.ts): the last part of the
# dashboard's path, such as "keep-your-pay-act". Anything else is ignored.
DASHBOARD_HEADER = "policyengine-dashboard"
DASHBOARD_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_DASHBOARD_NAME_LENGTH = 63
AUTHENTICATION_REQUIRED_MESSAGE = "Authentication is required"
AUTHENTICATION_UNAVAILABLE_MESSAGE = "Authentication is unavailable"
BEARER_CHALLENGE = "Bearer"
# The routes that answer without a credential while enforcement is on,
# matched on the decoded path the routers match, exactly.
PUBLIC_ROUTES = frozenset(
    {("GET", "/health"), ("HEAD", "/health"), ("GET", "/v2/openapi.json")}
)
CORS_PREFLIGHT_METHOD = "OPTIONS"
# The MCP server's address, its OAuth protected resource metadata (RFC 9728)
# and the domain check file Google's Connected Apps platform reads, matched
# on the decoded path the routers match, exactly, for every method. The MCP
# server answers every method on all three: it checks the token for its
# address, the other two are public, and other methods get 405.
MCP_PATH = "/v2/mcp"
MCP_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource/v2/mcp"
MCP_GOOGLE_CONNECTED_APPS_PATH = "/.well-known/google-connected-apps"
MCP_PATHS = frozenset(
    {MCP_PATH, MCP_RESOURCE_METADATA_PATH, MCP_GOOGLE_CONNECTED_APPS_PATH}
)
# The attribute of the app's ``state`` that is True once the app serves the
# MCP server's routes (``asgi_factory.create_asgi_app``).
MCP_SERVED_STATE = "mcp_served"
CORS_PREFLIGHT_HEADERS = ("origin", "access-control-request-method")
REFUSAL_EVENT = "public_api_credential_refused"
UNAVAILABLE_EVENT = "public_api_credential_check_unavailable"

_request_caller: ContextVar[RequestCaller | None] = ContextVar(
    "policyengine_api_request_caller",
    default=None,
)


def authentication_required_response() -> Response:
    """Return the Public API's refusal of a request without a valid credential."""
    return JSONResponse(
        {"status": "error", "message": AUTHENTICATION_REQUIRED_MESSAGE},
        status_code=401,
        headers={"WWW-Authenticate": BEARER_CHALLENGE},
    )


def authentication_unavailable_response() -> Response:
    """Return the answer to a bearer token this deployment cannot check."""
    return JSONResponse(
        {"status": "error", "message": AUTHENTICATION_UNAVAILABLE_MESSAGE},
        status_code=503,
    )


def caller_attributes(caller: RequestCaller) -> dict[str, str]:
    """Return the observability attributes that identify ``caller``."""
    attributes = {CALLER_KIND_ATTRIBUTE: caller.kind.value}
    if caller.client_id is not None:
        attributes[CALLER_CLIENT_ID_ATTRIBUTE] = caller.client_id
    if caller.dashboard is not None:
        attributes[CALLER_DASHBOARD_ATTRIBUTE] = caller.dashboard
    return attributes


def _dashboard_name(request: Request) -> str | None:
    """Return the dashboard ``request`` names, or None without a valid name."""
    name = request.headers.get(DASHBOARD_HEADER, "")
    if len(name) > MAX_DASHBOARD_NAME_LENGTH:
        return None
    return name if DASHBOARD_NAME_PATTERN.fullmatch(name) else None


def bind_request_caller(caller: RequestCaller) -> Token[RequestCaller | None]:
    """Bind ``caller`` to the current request; reset it with the token."""
    return _request_caller.set(caller)


def reset_request_caller(token: Token[RequestCaller | None]) -> None:
    """Restore the caller bound before :func:`bind_request_caller`."""
    _request_caller.reset(token)


def current_request_caller() -> RequestCaller | None:
    """Return the current request's checked caller, if the ASGI shell bound one."""
    return _request_caller.get()


def is_public_request(request: Request) -> bool:
    """Return whether ``request`` may be served without a credential.

    A CORS preflight is an ``OPTIONS`` request with ``Origin`` that names the
    method it precedes in ``Access-Control-Request-Method``, as the CORS
    middleware defines one; it carries no credential. The middleware answers
    those before this check, so the exemption only keeps that answer from
    depending on the middleware's position. An ``OPTIONS`` request without
    either header is refused like any other. The MCP server's paths are
    public for every method: the MCP server refuses requests without its
    token itself.
    """
    method = request.method
    if method == CORS_PREFLIGHT_METHOD and all(
        header in request.headers for header in CORS_PREFLIGHT_HEADERS
    ):
        return True
    return is_mcp_request(request) or (method, request.scope["path"]) in PUBLIC_ROUTES


def is_mcp_request(request: Request) -> bool:
    """Return whether ``request`` is for one of the MCP server's paths.

    Only where the app serves the MCP server: elsewhere nothing would check
    those paths' credentials, so they stay ordinary paths.
    """
    if request.scope["path"] not in MCP_PATHS:
        return False
    application = request.scope.get("app")
    return getattr(getattr(application, "state", None), MCP_SERVED_STATE, False) is True


def _identify(authorization: str) -> RequestCaller:
    """Load the settings and classify ``authorization``; may fetch signing keys."""
    return identify_caller(
        authorization, load_user_auth_settings(), load_server_issuer()
    )


def _request_attributes(request: Request) -> dict[str, str]:
    """Return the method, the routed path and the request ID of ``request``.

    The path is ``scope["path"]``, the decoded path the routers match.
    ``request.url`` is not used: Starlette rebuilds it from the ``Host``
    header, which the caller controls, so it can name another path or raise.
    """
    attributes = {
        "http.request.method": request.method,
        "url.path": request.scope["path"],
    }
    request_id = getattr(request.state, "policyengine_request_id", None)
    if isinstance(request_id, str):
        attributes["request.id"] = request_id
    return attributes


def _record_event(
    runtime: ObservabilityRuntime,
    name: str,
    *,
    severity: str,
    attributes: Callable[[], dict[str, str]],
) -> None:
    """Record one runtime event; building or recording it never fails a request."""
    # Telemetry must never fail the request.
    with contextlib.suppress(Exception):
        runtime.event(name, severity=severity, attributes=attributes())


def _record_refusal(
    runtime: ObservabilityRuntime,
    request: Request,
    reason: RefusalReason,
    *,
    client_id: str | None = None,
    caller_kind: CallerKind | None = None,
) -> None:
    def attributes() -> dict[str, str]:
        refusal = {"refusal_reason": reason.value}
        if client_id is not None:
            refusal[CALLER_CLIENT_ID_ATTRIBUTE] = client_id
        if caller_kind is not None:
            refusal[CALLER_KIND_ATTRIBUTE] = caller_kind.value
        return refusal | _request_attributes(request)

    _record_event(runtime, REFUSAL_EVENT, severity="INFO", attributes=attributes)


def _record_unavailable(
    runtime: ObservabilityRuntime, request: Request, error: Exception
) -> None:
    def attributes() -> dict[str, str]:
        return {"error_type": type(error).__name__} | _request_attributes(request)

    _record_event(runtime, UNAVAILABLE_EVENT, severity="WARNING", attributes=attributes)


async def check_request_caller(
    request: Request, runtime: ObservabilityRuntime
) -> RequestCaller | Response:
    """Return the request's caller, or the response that refuses it.

    A credential that fails validation is refused whether or not enforcement
    is on; with enforcement on, so is any non-public request that is not from
    a server. A server's caller includes the dashboard it names. A request
    for one of the MCP server's paths is the caller with no credential: the
    MCP server checks its token.
    """
    caller = await _checked_credential(request, runtime)
    if isinstance(caller, Response):
        return caller
    if caller.kind is CallerKind.SERVER:
        return replace(caller, dashboard=_dashboard_name(request))
    if is_public_request(request):
        return caller
    try:
        required = load_server_credential_requirement()
    except UserAuthConfigurationError as error:
        # Without a valid setting, whether to refuse is unknown: fail closed.
        _record_unavailable(runtime, request, error)
        return authentication_unavailable_response()
    if required:
        _record_refusal(
            runtime,
            request,
            RefusalReason.CREDENTIAL_REQUIRED,
            caller_kind=caller.kind,
        )
        return authentication_required_response()
    return caller


async def _checked_credential(
    request: Request, runtime: ObservabilityRuntime
) -> RequestCaller | Response:
    """Return the caller the request's credential shows, or its refusal.

    A request without ``Authorization``, or with one of only spaces and tabs,
    has no credential, and so does one for the MCP server's paths, whose
    token isn't checked here. One with two or more ``Authorization`` headers
    is refused, so no layer can read a different one from the layer that
    checked it. A token
    is checked in a worker thread, because fetching signing keys blocks.
    """
    authorization_values = request.headers.getlist(AUTHORIZATION_HEADER)
    if len(authorization_values) > 1:
        _record_refusal(runtime, request, RefusalReason.DUPLICATE_HEADER)
        return authentication_required_response()
    if is_mcp_request(request):
        # The MCP server checks its own token, issued for its own audience.
        return NO_CREDENTIAL
    authorization = authorization_values[0] if authorization_values else ""
    # Only HTTP whitespace (space and tab) makes a header blank; any other
    # character, such as a no-break space, is a credential to check.
    if not authorization.strip(HTTP_WHITESPACE):
        return NO_CREDENTIAL
    try:
        return await run_in_threadpool(_identify, authorization)
    except CredentialRefusedError as refusal:
        _record_refusal(runtime, request, refusal.reason, client_id=refusal.client_id)
        return authentication_required_response()
    except (CredentialCheckUnavailableError, UserAuthConfigurationError) as error:
        _record_unavailable(runtime, request, error)
        return authentication_unavailable_response()

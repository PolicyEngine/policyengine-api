"""The MCP server's three routes: two served by the MCP SDK, and Google's file.

``POST /v2/mcp`` takes MCP's Streamable HTTP requests, without sessions,
each answered with one JSON response. ``GET
/.well-known/oauth-protected-resource/v2/mcp`` answers the protected resource
metadata (RFC 9728) that names the MCP tenant, the Auth0 tenant where an MCP
client signs the person in. A request to ``/v2/mcp`` without an accepted
token is answered 401 with ``WWW-Authenticate: Bearer
resource_metadata="<that address>"``; :class:`~.token_support.McpTokenVerifier`
decides which tokens are accepted. ``GET /.well-known/google-connected-apps``
answers the domain check file Google's Connected Apps platform reads, when
``PUBLIC_API_GOOGLE_CONNECTED_APPS_FILE`` sets one, and 404 otherwise.

Where the app serves them, the three paths skip API v1's caller check, for
every method (``request_caller.MCP_PATHS``). ``/v2/mcp`` needs a token for
the MCP server's own audience, which API v1's caller check would refuse, and
the SDK checks it; the other two are public. Each path answers 405 to a
method it doesn't serve, so no request for them reaches another route.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mcp.server.auth.routes import create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from policyengine_api.constants import VERSION
from policyengine_api.fastapi_routes.v2.mcp.read_tool_support import (
    register_read_tools,
)
from policyengine_api.fastapi_routes.v2.mcp.token_support import (
    McpConfigurationError,
    McpTokenVerifier,
)
from policyengine_api.observability import get_runtime
from policyengine_api.request_caller import (
    MCP_GOOGLE_CONNECTED_APPS_PATH,
    MCP_PATH,
    MCP_RESOURCE_METADATA_PATH,
)

if TYPE_CHECKING:
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from policyengine_observability import (  # type: ignore[import-untyped]  # policyengine-observability ships no type information
        ObservabilityRuntime,
    )
    from starlette.requests import Request

    from policyengine_api.fastapi_routes.dependencies import NativeRouteDependencies
    from policyengine_api.fastapi_routes.v2.mcp.token_support import McpSettings

MCP_SERVER_NAME = "PolicyEngine"
MCP_SERVER_INSTRUCTIONS = (
    "Read your saved PolicyEngine reports, reforms and households, and search "
    "the parameters and variables of PolicyEngine's tax-benefit models. Every "
    "tool takes a country: us or uk."
)


@dataclass(frozen=True)
class McpRoutes:
    """The MCP server's routes, and the session manager the app's lifespan runs.

    ``session_manager.run()`` must be entered once, while the app serves:
    the SDK refuses requests outside it.
    """

    routes: tuple[Route, ...]
    session_manager: StreamableHTTPSessionManager


def _auth_settings(settings: McpSettings) -> AuthSettings:
    """Return the SDK's settings for the MCP address and the MCP tenant."""
    return AuthSettings(
        # The protected resource metadata names it as the one place to sign in.
        issuer_url=AnyHttpUrl(settings.mcp_issuer),
        resource_server_url=AnyHttpUrl(settings.resource_url),
        # Auth0 issues the MCP server's tokens with no scopes of its own.
        required_scopes=[],
        # McpTokenVerifier checks the token's audience and reports the MCP
        # address as its resource, so this comparison holds for every token
        # it accepts; it is kept so that a verifier that didn't would fail.
        validate_token_resource=True,
    )


def build_mcp_server(
    dependencies: NativeRouteDependencies,
    settings: McpSettings,
    *,
    runtime: ObservabilityRuntime | None = None,
) -> MCPServer:
    """Build the MCP server with its read tools and its token check."""
    server = MCPServer(
        MCP_SERVER_NAME,
        instructions=MCP_SERVER_INSTRUCTIONS,
        version=VERSION,
        token_verifier=McpTokenVerifier(settings, runtime or get_runtime()),
        auth=_auth_settings(settings),
        # API v1 configures logging; the SDK must leave it alone.
        log_level=None,
        subscriptions=False,
    )
    register_read_tools(server, dependencies, settings)
    return server


def _google_connected_apps_app(settings: McpSettings) -> Starlette:
    """Return the app that answers Google's domain check file.

    It answers ``GET`` and ``HEAD`` with the file exactly as set, as
    ``application/json`` with 200 and no redirect, as Google's prerequisites
    ask; 404 where no file is set; and 405 to every other method.
    """
    google_file = settings.google_connected_apps_file

    async def google_connected_apps_file(_request: Request) -> Response:
        if google_file is None:
            return Response(status_code=404)
        return Response(google_file, media_type="application/json")

    return Starlette(
        routes=[
            Route(
                MCP_GOOGLE_CONNECTED_APPS_PATH,
                endpoint=google_connected_apps_file,
                methods=["GET"],
            )
        ]
    )


def build_mcp_routes(
    dependencies: NativeRouteDependencies,
    settings: McpSettings,
    *,
    runtime: ObservabilityRuntime | None = None,
) -> McpRoutes:
    """Return the MCP server's three routes and its session manager.

    The MCP address's endpoint is the SDK's HTTP app, which checks the token
    and routes the request by its path again. It answers only requests whose
    ``Host`` is the MCP address's, and whose ``Origin``, when sent, is that
    address's origin. The protected resource metadata's endpoint is a small
    app holding only the SDK's public metadata route, so no token sent with
    it is checked, and Google's domain check file has one of its own. Each
    endpoint answers every method, 405 for those it doesn't serve, because
    API v1's caller check leaves the three paths to the MCP server for every
    method.
    """
    server = build_mcp_server(dependencies, settings, runtime=runtime)
    auth = server.settings.auth
    if auth is None or auth.resource_server_url is None:
        msg = "The MCP server was built without its resource address"
        raise McpConfigurationError(msg)
    (metadata_route,) = create_protected_resource_routes(
        resource_url=auth.resource_server_url,
        authorization_servers=[auth.issuer_url],
        # The SDK's own rule, which its 401 challenge follows too.
        scopes_supported=(
            auth.required_scopes
            if auth.scopes_supported is None
            else auth.scopes_supported
        ),
    )
    if metadata_route.path != MCP_RESOURCE_METADATA_PATH:
        msg = f"The MCP SDK serves the metadata at {metadata_route.path}"
        raise McpConfigurationError(msg)
    sdk_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[settings.host],
            allowed_origins=[settings.origin],
        ),
    )
    return McpRoutes(
        routes=(
            Route(MCP_PATH, endpoint=sdk_app, name="mcp"),
            Route(
                MCP_RESOURCE_METADATA_PATH,
                endpoint=Starlette(routes=[metadata_route]),
                name="mcp_resource_metadata",
            ),
            Route(
                MCP_GOOGLE_CONNECTED_APPS_PATH,
                endpoint=_google_connected_apps_app(settings),
                name="mcp_google_connected_apps",
            ),
        ),
        session_manager=server.session_manager,
    )

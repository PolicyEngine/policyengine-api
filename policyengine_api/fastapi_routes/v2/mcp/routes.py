"""The MCP server's two routes, served by the MCP SDK's own HTTP app.

``POST /v2/mcp`` takes MCP's Streamable HTTP requests, without sessions,
each answered with one JSON response. ``GET
/.well-known/oauth-protected-resource/v2/mcp`` answers the protected resource
metadata (RFC 9728) that names the users' Auth0 tenant, where an MCP client
signs the person in. A request to ``/v2/mcp`` without an accepted token is
answered 401 with ``WWW-Authenticate: Bearer resource_metadata="<that
address>"``; :class:`~.token_support.McpTokenVerifier` decides which tokens
are accepted.

Both routes skip API v1's caller check (``request_caller.MCP_PATHS``): the
SDK checks the token itself, for the MCP server's audience, which API v1's
caller check would refuse.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.routing import Route

from policyengine_api.constants import VERSION
from policyengine_api.fastapi_routes.v2.mcp.read_tool_support import (
    register_read_tools,
)
from policyengine_api.fastapi_routes.v2.mcp.token_support import McpTokenVerifier
from policyengine_api.observability import get_runtime
from policyengine_api.request_caller import MCP_PATH, MCP_RESOURCE_METADATA_PATH

if TYPE_CHECKING:
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from policyengine_observability import (  # type: ignore[import-untyped]  # policyengine-observability ships no type information
        ObservabilityRuntime,
    )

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
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.issuer),
            resource_server_url=AnyHttpUrl(settings.resource_url),
            # Auth0 issues the MCP server's tokens with no scopes of its own.
            required_scopes=[],
            # McpTokenVerifier checks the audience and reports the MCP address.
            validate_token_resource=True,
        ),
        # API v1 configures logging; the SDK must leave it alone.
        log_level=None,
        subscriptions=False,
    )
    register_read_tools(server, dependencies, settings)
    return server


def build_mcp_routes(
    dependencies: NativeRouteDependencies,
    settings: McpSettings,
    *,
    runtime: ObservabilityRuntime | None = None,
) -> McpRoutes:
    """Return the MCP server's two routes and its session manager.

    Each route's endpoint is the SDK's HTTP app, which routes the request by
    its path again. It answers only requests whose ``Host`` is the MCP
    address's, and whose ``Origin``, when sent, is that address's origin.
    """
    server = build_mcp_server(dependencies, settings, runtime=runtime)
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
                endpoint=sdk_app,
                name="mcp_resource_metadata",
            ),
        ),
        session_manager=server.session_manager,
    )

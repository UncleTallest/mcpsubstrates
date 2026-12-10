"""
MCP Streamable HTTP Transport for MCPSubstrates

Bridges the MCP protocol (Streamable HTTP transport) to our existing
SubprocessManager, enabling Claude Desktop/Cowork to connect directly
as a remote MCP connector.

Architecture:
  - MCP Server (low-level) handles protocol: initialize, tools/list, tools/call
  - StreamableHTTPSessionManager handles HTTP transport + sessions
  - SDK auth routes provide spec-compliant OAuth (metadata, PKCE, dynamic registration)
  - Per-user context via asyncio ContextVar (user_id from OAuth access token subject)
  - Mounted in FastAPI at /mcp as an ASGI sub-application
"""

from __future__ import annotations

import logging
import os
from contextvars import ContextVar
from typing import Any

import jsonschema

from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp.server.lowlevel.server import Server as MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.auth.middleware.bearer_auth import (
    BearerAuthBackend,
    AuthenticatedUser,
)
from mcp.server.auth.provider import ProviderTokenVerifier
import mcp.types as mcp_types

from .database import get_db, SessionLocal, User, MCPServer as MCPServerModel
from .shared_files import note_created
from .registry import can_access_server, get_manager, get_enabled_server_names, resolve_tool_tokens, tool_input_schema
from .oauth_provider import MCPSubstratesOAuthProvider

logger = logging.getLogger(__name__)

# ContextVar to pass authenticated user into MCP handlers
_current_user: ContextVar[User | None] = ContextVar("current_user", default=None)
_current_db: ContextVar[Any] = ContextVar("current_db", default=None)

# The issuer URL — must match what clients discover via /.well-known
ISSUER_URL = os.getenv(
    "OAUTH_ISSUER_URL",
    "https://mcpsubstrates.uncletallest-productions.org",
)


def _resolve_user_from_subject(db, subject: str | None) -> User | None:
    """Look up the DB User from an OAuth access token subject (user_id as string)."""
    if not subject:
        return None
    try:
        user_id = int(subject)
    except (ValueError, TypeError):
        return None
    return db.query(User).filter(User.id == user_id).first()


def _validate_arguments(manager, server_name: str, tool_name: str,
                        arguments: dict[str, Any]) -> str | None:
    """Validate the original arguments after the hub checks account selection."""
    for t in manager.get_tools_for_servers([server_name]):
        if t.name == tool_name:
            schema = tool_input_schema(t) or {}
            if not schema:
                return None
            try:
                jsonschema.validate(instance=arguments, schema=schema)
            except jsonschema.ValidationError as e:
                return e.message
            return None
    return None


def _build_mcp_server() -> MCPServer:
    """Build the low-level MCP Server with tool handlers that bridge to SubprocessManager."""

    server = MCPServer(
        name="MCPSubstrates",
        version="0.2.0",
        instructions="MCP servers across substrates. Tools are namespaced by server.",
    )

    @server.list_tools()
    async def list_tools() -> list[mcp_types.Tool]:
        user = _current_user.get()
        db = _current_db.get()
        manager = get_manager()

        if user and db:
            enabled_names = get_enabled_server_names(db, user)
        else:
            # Anonymous discovery lists only the public catalog.
            if db:
                enabled_names = [
                    s.name for s in db.query(MCPServerModel).filter(
                        MCPServerModel.enabled == True
                    ).all() if can_access_server(s.name)
                ]
            else:
                enabled_names = []

        tools = manager.get_tools_for_servers(enabled_names)
        return [
            mcp_types.Tool(
                name=t.name,
                description=t.description,
                inputSchema=tool_input_schema(t),
            )
            for t in tools
        ]

    # validate_input=False: the hub validates itself, AFTER the account check --
    # see _validate_arguments for why the SDK's pre-handler validation can't be used.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[mcp_types.TextContent]:
        arguments = dict(arguments or {})
        original_arguments = dict(arguments)   # snapshot before `account` is popped
        user = _current_user.get()
        db = _current_db.get()
        manager = get_manager()

        if not user or not db:
            return [mcp_types.TextContent(type="text", text="Error: Authentication required")]

        server_name = manager.get_server_for_tool(name)
        if not server_name or not can_access_server(server_name, user):
            return [mcp_types.TextContent(type="text", text=f"Error: Unknown tool: {name}")]

        enabled_names = get_enabled_server_names(db, user)
        if server_name not in enabled_names:
            return [mcp_types.TextContent(
                type="text",
                text=f"Error: Server '{server_name}' is not enabled for your account",
            )]

        # For user_provided servers, inject user's tokens
        env_overrides = None
        db_server = db.query(MCPServerModel).filter(MCPServerModel.name == server_name).first()
        if db_server and db_server.token_policy == "user_provided":
            try:
                env_overrides = resolve_tool_tokens(db, user, db_server, name, arguments)
            except ValueError as exc:
                return [mcp_types.TextContent(type="text", text=f"Error: {exc}")]

        validation_error = _validate_arguments(manager, server_name, name, original_arguments)
        if validation_error:
            return [mcp_types.TextContent(
                type="text",
                text=f"Error: Input validation error for {name}: {validation_error}",
            )]

        logger.info(f"MCP transport: routing {name} -> {server_name}")
        result = await manager.call_tool(name, arguments, env_overrides=env_overrides)
        if server_name == "iris":
            await note_created(db, user, name, original_arguments, result)

        # Convert subprocess result to MCP content
        if "error" in result and isinstance(result["error"], str):
            return [mcp_types.TextContent(type="text", text=f"Error: {result['error']}")]

        if "content" in result:
            contents = []
            for item in result["content"]:
                if isinstance(item, dict) and item.get("type") == "text":
                    contents.append(mcp_types.TextContent(type="text", text=item.get("text", "")))
                else:
                    contents.append(mcp_types.TextContent(type="text", text=str(item)))
            return contents if contents else [mcp_types.TextContent(type="text", text="(empty result)")]

        import json
        return [mcp_types.TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

    return server


class UserContextMiddleware:
    """
    ASGI middleware that resolves the authenticated OAuth user (from the SDK's
    BearerAuthBackend) into a DB User and sets ContextVars for the MCP handlers.

    Also supports legacy Bearer tokens from the old oauth.py flow (dashboard compat).
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        db = SessionLocal()
        user = None

        try:
            # Check if the SDK auth middleware already authenticated the user
            auth_user = scope.get("user")
            if isinstance(auth_user, AuthenticatedUser):
                subject = auth_user.access_token.subject
                user = _resolve_user_from_subject(db, subject)
            else:
                # Fallback: try legacy token validation (dashboard compat)
                headers = dict(scope.get("headers", []))
                auth_header = headers.get(b"authorization", b"").decode()
                if auth_header.startswith("Bearer "):
                    from .oauth import validate_token
                    user = validate_token(auth_header, db)

            if user is None and scope["type"] == "http":
                # MCP authorization spec: no valid token -> 401 pointing at the protected-resource metadata,
                # so clients start OAuth instead of carrying on anonymously.
                metadata = ISSUER_URL.rstrip("/") + "/.well-known/oauth-protected-resource/mcp"
                response = JSONResponse(
                    {"error": "invalid_token", "error_description": "Authentication required"},
                    status_code=401,
                    headers={"WWW-Authenticate": f'Bearer error="invalid_token", '
                                                 f'error_description="Authentication required", '
                                                 f'resource_metadata="{metadata}"'},
                )
                await response(scope, receive, send)
                return

            token_user = _current_user.set(user)
            token_db = _current_db.set(db)
            try:
                await self.app(scope, receive, send)
            finally:
                _current_user.reset(token_user)
                _current_db.reset(token_db)
        finally:
            db.close()


# Module-level session manager — lifecycle managed by FastAPI startup/shutdown
_session_manager: StreamableHTTPSessionManager | None = None
_session_manager_cm: Any = None


async def start_mcp_transport():
    """Call from FastAPI startup event to initialize the MCP session manager."""
    global _session_manager, _session_manager_cm
    mcp_server = _build_mcp_server()
    _session_manager = StreamableHTTPSessionManager(
        app=mcp_server,
        stateless=True,
    )
    _session_manager_cm = _session_manager.run()
    await _session_manager_cm.__aenter__()
    logger.info("MCP Streamable HTTP transport ready")


async def stop_mcp_transport():
    """Call from FastAPI shutdown event to tear down the MCP session manager."""
    global _session_manager_cm
    if _session_manager_cm:
        await _session_manager_cm.__aexit__(None, None, None)
        _session_manager_cm = None
    logger.info("MCP Streamable HTTP transport stopped")


class MCPEndpoint:
    """ASGI endpoint that delegates to the session manager."""
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if _session_manager is None:
            raise RuntimeError("MCP transport not started — call start_mcp_transport() first")
        await _session_manager.handle_request(scope, receive, send)


def _get_provider_and_verifier():
    """Shared provider + verifier instances."""
    provider = MCPSubstratesOAuthProvider()
    token_verifier = ProviderTokenVerifier(provider)
    return provider, token_verifier


def get_root_auth_routes() -> list[Route]:
    """
    Auth routes that MUST be mounted at the domain root level:
      - /.well-known/oauth-authorization-server (RFC 8414 metadata)
      - /.well-known/oauth-protected-resource/mcp (RFC 9728 resource metadata)
      - /authorize, /token, /register, /revoke

    Claude's connector discovers these at the root, not under /mcp.
    Call from main.py: for route in get_root_auth_routes(): app.routes.append(route)
    """
    issuer_url = AnyHttpUrl(ISSUER_URL)
    resource_url = AnyHttpUrl(ISSUER_URL.rstrip("/") + "/mcp")

    provider, _ = _get_provider_and_verifier()

    # RFC 8414 auth server metadata + OAuth endpoints
    auth_routes = create_auth_routes(
        provider=provider,
        issuer_url=issuer_url,
        service_documentation_url=AnyHttpUrl(ISSUER_URL.rstrip("/") + "/dashboard"),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["mcp:tools", "mcp:read"],
            # Grant every advertised scope at registration: clients such as Gemini request all of
            # scopes_supported at /authorize and are refused (invalid_scope) if registration gave fewer.
            default_scopes=["mcp:tools", "mcp:read"],
        ),
        revocation_options=RevocationOptions(enabled=True),
    )

    # RFC 9728 protected resource metadata (tells client which auth server to use)
    resource_routes = create_protected_resource_routes(
        resource_url=resource_url,
        authorization_servers=[issuer_url],
        scopes_supported=["mcp:tools", "mcp:read"],
        resource_name="MCPSubstrates",
        resource_documentation=AnyHttpUrl(ISSUER_URL.rstrip("/") + "/dashboard"),
    )

    return auth_routes + resource_routes


def create_mcp_app() -> Starlette:
    """
    Create a Starlette sub-application serving the MCP Streamable HTTP endpoint.

    Auth routes are NOT included here — they must be mounted at domain root
    via get_root_auth_routes(). This app only handles the MCP protocol at "/".

    Mount in FastAPI:
        app.mount("/mcp", create_mcp_app())
        for route in get_root_auth_routes():
            app.routes.insert(0, route)
    """
    _, token_verifier = _get_provider_and_verifier()

    # MCP endpoint route
    mcp_route = Route("/", endpoint=MCPEndpoint(), methods=["GET", "POST", "DELETE"])

    starlette_app = Starlette(
        routes=[mcp_route],
        middleware=[
            # SDK bearer auth — validates access tokens, populates scope["user"]
            Middleware(AuthenticationMiddleware, backend=BearerAuthBackend(token_verifier)),
            # Our middleware — resolves OAuth subject to DB User, sets ContextVars
            Middleware(UserContextMiddleware),
        ],
    )

    return starlette_app

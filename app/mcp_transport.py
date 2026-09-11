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
from .registry import get_manager, get_enabled_server_names, get_user_tokens, get_user_accounts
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


def _tool_takes_account(manager, server_name: str, tool_name: str) -> bool:
    """True if this tool's input schema declares an `account` property.

    That's the multi-account marker (iris today): the backend advertises
    `account`, the hub consumes it to pick which stored token to inject.
    Data-driven from the schema so a future multi-account server needs no
    hub change.
    """
    for t in manager.get_tools_for_servers([server_name]):
        if t.name == tool_name:
            props = (t.input_schema or {}).get("properties", {}) or {}
            return "account" in props
    return False


def _validate_arguments(manager, server_name: str, tool_name: str,
                        arguments: dict[str, Any]) -> str | None:
    """Validate call arguments against the tool's advertised inputSchema.

    Replaces the MCP SDK's built-in check (call_tool(validate_input=True)),
    which runs BEFORE our handler. Iris lists `account` in `required`
    (2026-09-11) so clients send it up front; left to the SDK, an omitted
    account would fail with a generic "'account' is a required property" and
    _missing_account_message -- the one that names the caller's connected
    accounts -- would never fire. So the hub owns ordering: account check
    first, then this. Validate the ORIGINAL arguments (account still present);
    call_tool pops it before forwarding. Returns the error text, or None.
    """
    for t in manager.get_tools_for_servers([server_name]):
        if t.name == tool_name:
            schema = t.input_schema or {}
            if not schema:
                return None
            try:
                jsonschema.validate(instance=arguments, schema=schema)
            except jsonschema.ValidationError as e:
                return e.message
            return None
    return None


def _missing_account_message(user: User, server_name: str, tool_name: str,
                             accounts: list[str]) -> str:
    """Explain the failure and hand the caller a concrete next call.

    Operator policy (2026-09-11): a multi-account call with no `account`
    ALWAYS fails -- even when only one account is connected -- so cognates
    build the habit of naming it. Never guess: the old fallback (unlabeled
    legacy token, else oldest-connected account) silently authenticated as
    the wrong account, surfacing as invalid_grant or, worse, as a successful
    write into someone else's Drive.
    """
    signed_in = user.email
    head = (
        f"Error: no 'account' given for {tool_name}. {server_name} calls must name the "
        f"account explicitly -- the hub no longer guesses. You're signed in to "
        f"MCPSubstrates as {signed_in}."
    )
    if not accounts:
        return (
            f"{head} You have no {server_name} accounts connected yet -- connect one at "
            f"/dashboard, then re-run with account=\"<that account's email>\"."
        )
    listed = ", ".join(accounts)
    own = next((a for a in accounts if a.lower() == (signed_in or "").lower()), None)
    if own:
        return (
            f"{head} Connected {server_name} accounts: {listed}. If {own} is the right one, "
            f"re-run with account=\"{own}\"; otherwise pass one of the others."
        )
    return (
        f"{head} Connected {server_name} accounts: {listed} (your sign-in email isn't "
        f"one of them). Re-run with account set to the one this call should use."
    )


def _build_mcp_server() -> MCPServer:
    """Build the low-level MCP Server with tool handlers that bridge to SubprocessManager."""

    server = MCPServer(
        name="MCPSubstrates",
        version="0.2.0",
        instructions="MCP servers across substrates. Tools are namespaced by server (forgejo_, github_, obsidian_, iris_).",
    )

    @server.list_tools()
    async def list_tools() -> list[mcp_types.Tool]:
        user = _current_user.get()
        db = _current_db.get()
        manager = get_manager()

        if user and db:
            enabled_names = get_enabled_server_names(db, user)
        else:
            # No auth — return all globally enabled tools (discovery)
            if db:
                enabled_names = [
                    s.name for s in db.query(MCPServerModel).filter(
                        MCPServerModel.enabled == True
                    ).all()
                ]
            else:
                enabled_names = []

        tools = manager.get_tools_for_servers(enabled_names)
        return [
            mcp_types.Tool(
                name=t.name,
                description=t.description,
                inputSchema=t.input_schema,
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
        if not server_name:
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
            # Multi-account: extract account param (e.g. Google email for iris)
            # and use it for token lookup. Strip it from arguments before forwarding
            # to the subprocess — the backend server doesn't know about accounts.
            account_label = arguments.pop("account", None)
            if isinstance(account_label, str):
                account_label = account_label.strip() or None
            if account_label is None and _tool_takes_account(manager, server_name, name):
                accounts = get_user_accounts(db, user, server_name)
                return [mcp_types.TextContent(
                    type="text",
                    text=_missing_account_message(user, server_name, name, accounts),
                )]
            user_tokens = get_user_tokens(db, user, server_name, account_label=account_label)
            required_keys = [k.strip() for k in (db_server.token_env_keys or "").split(",") if k.strip()]
            missing = [k for k in required_keys if k not in user_tokens]
            if missing:
                return [mcp_types.TextContent(
                    type="text",
                    text=f"Error: Missing required tokens for '{server_name}': {missing}. "
                         f"Set them via the dashboard at /dashboard.",
                )]
            env_overrides = user_tokens

        validation_error = _validate_arguments(manager, server_name, name, original_arguments)
        if validation_error:
            return [mcp_types.TextContent(
                type="text",
                text=f"Error: Input validation error for {name}: {validation_error}",
            )]

        logger.info(f"MCP transport: routing {name} -> {server_name}")
        result = await manager.call_tool(name, arguments, env_overrides=env_overrides)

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
            default_scopes=["mcp:tools"],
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

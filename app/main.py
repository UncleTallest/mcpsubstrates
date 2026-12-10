"""
MCPSubstrates Main Application

FastAPI app that proxies MCP tool calls to backend servers.
Discovery via subprocess JSON-RPC, per-user tool curation via DB.
"""

from fastapi import FastAPI, Request, HTTPException, Depends, Header
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from pathlib import Path
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from datetime import datetime
import os
import logging

from .database import get_db, init_db, MCPServer, UserServerToken, AccessRequest
from .oauth import router as oauth_router, validate_token as _legacy_validate_token
from .oauth_provider import MCPSubstratesOAuthProvider
from .registry import (
    can_access_server,
    load_servers, get_manager, get_enabled_server_names,
    enable_server_for_user, disable_server_for_user,
    set_user_token, delete_user_tokens, get_user_tokens, get_user_accounts,
    get_server_info, get_server_extra, resolve_tool_tokens, tool_input_schema,
)
from .mcp_transport import create_mcp_app, get_root_auth_routes, start_mcp_transport, stop_mcp_transport
from .google_oauth import router as google_oauth_router
from .google_grants import find_google_token, verified_scopes
from .google_scopes import FEATURE_SCOPES
from .login import router as login_router
from .iris_picker import router as iris_picker_router
from .shared_files import note_created
from .prepared_sets import router as prepared_sets_router
from .oauth_metadata_fix import IssuerSlashMiddleware

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Shared OAuth provider instance for token validation
_oauth_provider = MCPSubstratesOAuthProvider()


async def validate_token_unified(authorization: str, db) -> "User | None":
    """Validate a bearer token against both new SDK tokens and legacy tokens."""
    if not authorization:
        return None

    # Try new SDK tokens first
    token_str = authorization.replace("Bearer ", "") if authorization.startswith("Bearer ") else authorization
    access_token = await _oauth_provider.load_access_token(token_str)

    if access_token and access_token.subject:
        from .database import User
        try:
            user_id = int(access_token.subject)
            user = db.query(User).filter(User.id == user_id).first()
            if user:
                return user
        except (ValueError, TypeError):
            pass

    # Fallback: legacy tokens
    return _legacy_validate_token(authorization, db)

# ---------------------------------------------------------------------------
# Dashboard and its assets: static files in app/static/
# ---------------------------------------------------------------------------
STATIC_DIR = Path(__file__).with_name("static")

# Create FastAPI app
app = FastAPI(
    title="MCPSubstrates",
    description="MCP servers across substrates",
    version="0.2.0",
)

# Include OAuth router
app.include_router(oauth_router)

# Include Google OAuth flow (iris / Google Drive)
app.include_router(google_oauth_router)

# Login / register routes (user identity gate for OAuth authorize flow)
app.include_router(login_router)

# Iris Drive Picker: config and short-lived drive.file credentials for the dashboard
app.include_router(iris_picker_router)
app.include_router(prepared_sets_router)


@app.middleware("http")
async def no_store_auth_pages(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/login", "/request-access"}:
        response.headers["Cache-Control"] = "no-store"
    return response

# CORS middleware
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "https://claude.ai").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount MCP Streamable HTTP transport at /mcp
# Claude Desktop/Cowork connects here as a remote MCP connector
app.mount("/mcp", create_mcp_app())

# Mount OAuth + resource metadata routes at domain root
# Claude discovers these via /.well-known/* (RFC 8414, RFC 9728)
for route in get_root_auth_routes():
    app.routes.insert(0, route)

# Issuer without the trailing slash Pydantic adds (RFC 8414 3.3; Gemini). See app/oauth_metadata_fix.py
app.add_middleware(IssuerSlashMiddleware)


# --- Middleware to rewrite /mcp -> /mcp/ internally (avoids 307 redirect) ---
# Starlette's Mount redirects /mcp to /mcp/ with a 307, but MCP clients
# don't follow POST redirects properly. This rewrites the path in-place.
from starlette.types import ASGIApp as _ASGIApp, Receive as _Receive, Scope as _Scope, Send as _Send


class _RewriteMCPPath:
    def __init__(self, app: _ASGIApp):
        self.app = app

    async def __call__(self, scope: _Scope, receive: _Receive, send: _Send) -> None:
        if scope["type"] == "http" and scope["path"] == "/mcp":
            scope = dict(scope)
            scope["path"] = "/mcp/"
        await self.app(scope, receive, send)


app.add_middleware(_RewriteMCPPath)


@app.on_event("startup")
async def startup_event():
    """Initialize database, load server configs, discover tools."""
    logger.info("Initializing database...")
    init_db()

    # Load servers from config and sync to DB
    db = next(get_db())
    try:
        manager = load_servers(db)
        logger.info("Discovering tools from backend servers...")
        results = await manager.discover_all()
        total = sum(len(tools) for tools in results.values())
        logger.info(f"Discovery complete: {total} tools from {len(results)} servers")
        for name, tools in results.items():
            logger.info(f"  {name}: {len(tools)} tools")
    finally:
        db.close()

    # Start background re-discovery loop for remote backends that may
    # have been unreachable at startup (retries every 60s until recovered)
    manager.start_rediscovery_loop()

    # Start MCP Streamable HTTP transport
    await start_mcp_transport()


@app.on_event("shutdown")
async def shutdown_event():
    """Tear down MCP transport and background tasks."""
    manager = get_manager()
    manager.stop_rediscovery_loop()
    await stop_mcp_transport()


@app.get("/")
async def root():
    """Root endpoint — platform info."""
    manager = get_manager()
    all_tools = [tool for tool in manager.get_all_tools() if can_access_server(tool.server_name)]
    server_counts = {}
    for t in all_tools:
        server_counts[t.server_name] = server_counts.get(t.server_name, 0) + 1

    return {
        "platform": "MCPSubstrates",
        "version": "0.2.0",
        "tagline": "MCP servers across substrates",
        "status": "operational",
        "servers": server_counts,
        "total_tools": len(all_tools),
        "oauth": {
            "authorize": "/oauth/authorize",
            "token": "/oauth/token",
        },
        "mcp": {
            "endpoint": "/mcp",
            "transport": "streamable-http",
            "legacy_endpoint": "/sse",
        },
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    manager = get_manager()
    return {
        "status": "healthy",
        "tools_discovered": len(manager.get_all_tools()),
    }


@app.get("/servers")
async def list_servers(
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """List available servers with tool counts, token policy, and user status."""
    user = await validate_token_unified(authorization, db)
    manager = get_manager()

    # All servers in DB
    db_servers = db.query(MCPServer).filter(MCPServer.enabled == True).all()

    # User's enabled servers (if authenticated)
    enabled_names = get_enabled_server_names(db, user) if user else []

    servers = []
    for s in db_servers:
        if not can_access_server(s.name, user):
            continue
        tools = manager.get_tools_for_servers([s.name])
        entry = {
            "name": s.name,
            "display_name": s.display_name,
            "description": s.description,
            "tools_count": len(tools),
            "enabled": s.name in enabled_names,
            "token_policy": s.token_policy or "shared",
            "token_env_keys": [k.strip() for k in (s.token_env_keys or "").split(",") if k.strip()],
        }
        # Include oauth_provider if configured
        extra = get_server_extra(s.name)
        if "oauth_provider" in extra:
            entry["oauth_provider"] = extra["oauth_provider"]
        # For user_provided servers, indicate whether user has set tokens
        if user and s.token_policy == "user_provided":
            user_tokens = get_user_tokens(db, user, s.name)
            entry["has_tokens"] = len(user_tokens) > 0
            entry["tokens_set"] = list(user_tokens.keys())
            # Multi-account: list connected external accounts (e.g. Google emails)
            accounts = get_user_accounts(db, user, s.name)
            if accounts:
                entry["connected_accounts"] = accounts
                if s.name == "iris":
                    entry["google_features"] = {}
                    for account in accounts:
                        token = find_google_token(db, user.id, account)
                        scopes = verified_scopes(db, token)
                        entry["google_features"][account] = [
                            feature for feature, requested in FEATURE_SCOPES.items() if requested.issubset(scopes)
                        ]
        servers.append(entry)

    return {"servers": servers}


@app.post("/servers/{server_name}/enable")
async def enable_server(
    server_name: str,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Enable a server namespace for the authenticated user."""
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    info = get_server_info(db, server_name)
    if not info or not can_access_server(server_name, user):
        raise HTTPException(status_code=404, detail=f"Unknown server: {server_name}")

    enable_server_for_user(db, user, server_name)
    return {"status": "enabled", "server": server_name}


@app.post("/servers/{server_name}/disable")
async def disable_server(
    server_name: str,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Disable a server namespace for the authenticated user."""
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    info = get_server_info(db, server_name)
    if not info or not can_access_server(server_name, user):
        raise HTTPException(status_code=404, detail=f"Unknown server: {server_name}")

    disable_server_for_user(db, user, server_name)
    return {"status": "disabled", "server": server_name}


@app.post("/servers/{server_name}/token")
async def set_server_token(
    server_name: str,
    request: Request,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Set a per-user token for a user_provided server."""
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    if not can_access_server(server_name, user):
        raise HTTPException(status_code=404, detail=f"Unknown server: {server_name}")
    body = await request.json()
    env_key = body.get("env_key")
    env_value = body.get("env_value")

    if not env_key or not env_value:
        raise HTTPException(status_code=400, detail="env_key and env_value required")

    try:
        set_user_token(db, user, server_name, env_key, env_value)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"status": "token_set", "server": server_name, "env_key": env_key}


@app.delete("/servers/{server_name}/token")
async def delete_server_token(
    server_name: str,
    request: Request,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Delete per-user tokens for a server. Optionally scoped to one account."""
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    if not can_access_server(server_name, user):
        raise HTTPException(status_code=404, detail=f"Unknown server: {server_name}")

    # Check for account_label in query params (for per-account disconnect)
    account_label = request.query_params.get("account", None)

    try:
        delete_user_tokens(db, user, server_name, account_label=account_label)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if account_label:
        return {"status": "account_disconnected", "server": server_name, "account": account_label}
    return {"status": "tokens_deleted", "server": server_name}


@app.get("/me")
async def get_me(
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Return basic info about the authenticated user (email, is_admin)."""
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"email": user.email, "is_admin": user.is_admin}


@app.get("/admin/requests")
async def list_access_requests(
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """List all access requests (admin only)."""
    user = await validate_token_unified(authorization, db)
    if not user or not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    requests = db.query(AccessRequest).order_by(AccessRequest.created_at.desc()).all()
    return {"requests": [
        {
            "id": r.id,
            "email": r.email,
            "message": r.message,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            "reviewed_by": r.reviewed_by,
        }
        for r in requests
    ]}


@app.post("/admin/requests/{request_id}/approve")
async def approve_access_request(
    request_id: int,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Approve an access request (admin only). The email can now register."""
    user = await validate_token_unified(authorization, db)
    if not user or not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    req = db.query(AccessRequest).filter(AccessRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")
    req.status = "approved"
    req.reviewed_at = datetime.utcnow()
    req.reviewed_by = user.email
    db.commit()
    return {"status": "approved", "email": req.email}


@app.post("/admin/requests/{request_id}/reject")
async def reject_access_request(
    request_id: int,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Reject an access request (admin only)."""
    user = await validate_token_unified(authorization, db)
    if not user or not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    req = db.query(AccessRequest).filter(AccessRequest.id == request_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")
    req.status = "rejected"
    req.reviewed_at = datetime.utcnow()
    req.reviewed_by = user.email
    db.commit()
    return {"status": "rejected", "email": req.email}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    """Web dashboard for server/namespace management."""
    return FileResponse(STATIC_DIR / "dashboard.html", media_type="text/html",
                        headers={"Cache-Control": "no-store"})


_DASHBOARD_ASSETS = {
    "iris-drive-picker.js": "text/javascript",
    "shell-theme.css": "text/css",
    "shell-theme.js": "text/javascript",
}


@app.get("/assets/{name}", include_in_schema=False)
async def dashboard_asset(name: str):
    """Dashboard scripts and theme. Site and brand assets are served by Caddy from the site repo."""
    media_type = _DASHBOARD_ASSETS.get(name)
    if media_type is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(STATIC_DIR / name, media_type=media_type, headers={"Cache-Control": "no-cache"})


@app.post("/sse")
async def mcp_sse_endpoint(
    request: Request,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """
    SSE endpoint for MCP protocol.

    Routes tool calls to appropriate backend servers via subprocess.
    """
    # Validate OAuth token
    user = await validate_token_unified(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    logger.info(f"SSE request from user: {user.email}")

    # Parse incoming MCP request (JSON-RPC)
    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"Failed to parse request body: {e}")
        raise HTTPException(status_code=400, detail="Invalid JSON")

    method = body.get("method")
    params = body.get("params", {})
    msg_id = body.get("id")

    logger.info(f"MCP method: {method}")

    manager = get_manager()

    # --- tools/list ---
    if method == "tools/list":
        enabled_names = get_enabled_server_names(db, user)
        tools = manager.get_tools_for_servers(enabled_names)

        tool_schemas = []
        for t in tools:
            tool_schemas.append({
                "name": t.name,
                "description": t.description,
                "inputSchema": tool_input_schema(t),
            })

        return JSONResponse({
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": tool_schemas,
            },
        })

    # --- tools/call ---
    if method == "tools/call":
        tool_name = params.get("name")
        tool_arguments = dict(params.get("arguments") or {})
        original_arguments = dict(tool_arguments)   # snapshot before `account` is popped

        # Check user has access to this tool's server
        server_name = manager.get_server_for_tool(tool_name)
        if not server_name or not can_access_server(server_name, user):
            raise HTTPException(status_code=404, detail=f"Unknown tool: {tool_name}")

        enabled_names = get_enabled_server_names(db, user)
        if server_name not in enabled_names:
            raise HTTPException(
                status_code=403,
                detail=f"Server '{server_name}' is not enabled for your account",
            )

        # For user_provided servers, inject user's tokens into subprocess env
        env_overrides = None
        db_server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
        if db_server and db_server.token_policy == "user_provided":
            try:
                env_overrides = resolve_tool_tokens(db, user, db_server, tool_name, tool_arguments)
            except ValueError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc

        logger.info(f"Routing {tool_name} -> {server_name}")

        # Call via subprocess (with per-user token overrides if applicable)
        result = await manager.call_tool(tool_name, tool_arguments, env_overrides=env_overrides)
        if server_name == "iris":
            await note_created(db, user, tool_name, original_arguments, result)

        if "error" in result and isinstance(result["error"], str):
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {
                    "code": -32603,
                    "message": result["error"],
                },
            })

        return JSONResponse({
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": result,
        })

    # --- Unknown method ---
    return JSONResponse({
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {
            "code": -32601,
            "message": f"Method not found: {method}",
        },
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

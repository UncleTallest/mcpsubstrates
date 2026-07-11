"""
MCPSubstrates Main Application

FastAPI app that proxies MCP tool calls to backend servers.
Discovery via subprocess JSON-RPC, per-user tool curation via DB.
"""

from fastapi import FastAPI, Request, HTTPException, Depends, Header
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import os
import logging

from .database import get_db, init_db, MCPServer, UserServerToken
from .oauth import router as oauth_router, validate_token
from .registry import (
    load_servers, get_manager, get_enabled_server_names,
    enable_server_for_user, disable_server_for_user,
    set_user_token, delete_user_tokens, get_user_tokens, get_server_info,
)
from .mcp_transport import create_mcp_app, start_mcp_transport, stop_mcp_transport

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dashboard HTML (single-page, self-contained)
# ---------------------------------------------------------------------------
DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MCPSubstrates — Dashboard</title>
<style>
  :root { --bg: #0f1117; --card: #1a1d27; --border: #2a2d3a; --text: #e1e4ed;
    --muted: #8b8fa3; --accent: #6c8cff; --accent-dim: #3d5199;
    --green: #4caf7d; --red: #e05555; --orange: #e09a55; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: var(--bg); color: var(--text); padding: 2rem; max-width: 960px; margin: auto; }
  h1 { font-size: 1.5rem; margin-bottom: .25rem; }
  .tagline { color: var(--muted); font-size: .85rem; margin-bottom: 1.5rem; }
  .login-bar { display: flex; align-items: center; gap: .75rem; margin-bottom: 1.5rem;
    padding: .75rem 1rem; background: var(--card); border: 1px solid var(--border); border-radius: 8px; }
  .login-bar input { flex: 1; background: var(--bg); border: 1px solid var(--border);
    color: var(--text); padding: .4rem .6rem; border-radius: 4px; font-size: .85rem; }
  .login-bar button { background: var(--accent); color: #fff; border: none;
    padding: .4rem 1rem; border-radius: 4px; cursor: pointer; font-size: .85rem; }
  .login-bar button:hover { background: var(--accent-dim); }
  .status { font-size: .8rem; color: var(--muted); }
  .status.ok { color: var(--green); }
  .servers { display: grid; gap: 1rem; }
  .server-card { background: var(--card); border: 1px solid var(--border); border-radius: 8px;
    padding: 1rem 1.25rem; }
  .server-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: .5rem; }
  .server-name { font-weight: 600; font-size: 1rem; }
  .server-desc { color: var(--muted); font-size: .8rem; margin-bottom: .5rem; }
  .badge { display: inline-block; font-size: .7rem; padding: .15rem .5rem; border-radius: 12px;
    font-weight: 500; }
  .badge.shared { background: rgba(76,175,125,.15); color: var(--green); }
  .badge.user { background: rgba(224,154,85,.15); color: var(--orange); }
  .tools-count { color: var(--muted); font-size: .75rem; }
  .toggle { position: relative; width: 40px; height: 22px; }
  .toggle input { opacity: 0; width: 0; height: 0; }
  .toggle .slider { position: absolute; inset: 0; background: var(--border); border-radius: 12px;
    cursor: pointer; transition: .2s; }
  .toggle .slider::before { content: ''; position: absolute; width: 16px; height: 16px;
    left: 3px; top: 3px; background: var(--muted); border-radius: 50%; transition: .2s; }
  .toggle input:checked + .slider { background: var(--accent); }
  .toggle input:checked + .slider::before { transform: translateX(18px); background: #fff; }
  .token-section { margin-top: .75rem; padding-top: .75rem; border-top: 1px solid var(--border); }
  .token-row { display: flex; align-items: center; gap: .5rem; margin-bottom: .4rem; }
  .token-row label { font-size: .8rem; color: var(--muted); min-width: 180px; }
  .token-row input { flex: 1; background: var(--bg); border: 1px solid var(--border);
    color: var(--text); padding: .3rem .5rem; border-radius: 4px; font-size: .8rem; font-family: monospace; }
  .token-row .set-btn { background: var(--accent); color: #fff; border: none;
    padding: .3rem .6rem; border-radius: 4px; cursor: pointer; font-size: .75rem; }
  .token-row .set-btn:hover { background: var(--accent-dim); }
  .token-status { font-size: .7rem; margin-left: .25rem; }
  .token-status.set { color: var(--green); }
  .token-status.missing { color: var(--red); }
  .msg { padding: .5rem; margin-top: .5rem; border-radius: 4px; font-size: .8rem; }
  .msg.ok { background: rgba(76,175,125,.1); color: var(--green); }
  .msg.err { background: rgba(224,85,85,.1); color: var(--red); }
  .empty { color: var(--muted); text-align: center; padding: 2rem; }
</style>
</head>
<body>

<h1>MCPSubstrates</h1>
<p class="tagline">MCP servers across substrates &mdash; manage your namespaces and tokens</p>

<div class="login-bar">
  <button id="login-btn" onclick="login()">Login</button>
  <span id="conn-status" class="status"></span>
  <span id="token-display" style="font-size:.75rem;color:var(--muted);margin-left:auto;display:none">
    Token: <code id="token-preview"></code>
    <button onclick="copyToken()" style="background:var(--border);color:var(--text);border:none;padding:.2rem .4rem;border-radius:3px;cursor:pointer;font-size:.7rem;margin-left:.25rem">Copy</button>
    <button onclick="logout()" style="background:var(--red);color:#fff;border:none;padding:.2rem .4rem;border-radius:3px;cursor:pointer;font-size:.7rem;margin-left:.25rem">Logout</button>
  </span>
</div>

<div id="servers-container" class="servers">
  <div class="empty">Click Login to authenticate and manage your servers.</div>
</div>

<div id="flash" class="msg" style="display:none"></div>

<script>
const BASE = window.location.origin;
const MCP_BASE = BASE + '/mcp';
const DASHBOARD_CLIENT_ID = 'mcpsubstrates-dashboard';
const REDIRECT_URI = BASE + '/dashboard';
let TOKEN = '';

// --- PKCE helpers ---
function generateCodeVerifier() {
  const arr = new Uint8Array(32);
  crypto.getRandomValues(arr);
  return btoa(String.fromCharCode(...arr)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}
async function generateCodeChallenge(verifier) {
  const data = new TextEncoder().encode(verifier);
  const hash = await crypto.subtle.digest('SHA-256', data);
  return btoa(String.fromCharCode(...new Uint8Array(hash))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}

// --- Dynamic client registration ---
async function ensureClientRegistered() {
  // Check if client exists
  const r = await fetch(MCP_BASE + '/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      client_name: 'MCPSubstrates Dashboard',
      redirect_uris: [REDIRECT_URI],
      grant_types: ['authorization_code', 'refresh_token'],
      response_types: ['code'],
      token_endpoint_auth_method: 'none',
    }),
  });
  if (r.ok) {
    const data = await r.json();
    sessionStorage.setItem('dashboard_client_id', data.client_id);
    if (data.client_secret) sessionStorage.setItem('dashboard_client_secret', data.client_secret);
    return data.client_id;
  }
  // If registration fails (already exists?), use stored or default
  return sessionStorage.getItem('dashboard_client_id') || DASHBOARD_CLIENT_ID;
}

// --- OAuth login flow ---
async function login() {
  const clientId = await ensureClientRegistered();
  const verifier = generateCodeVerifier();
  const challenge = await generateCodeChallenge(verifier);
  sessionStorage.setItem('pkce_verifier', verifier);
  sessionStorage.setItem('oauth_client_id', clientId);

  const state = crypto.randomUUID();
  sessionStorage.setItem('oauth_state', state);

  const params = new URLSearchParams({
    response_type: 'code',
    client_id: clientId,
    redirect_uri: REDIRECT_URI,
    code_challenge: challenge,
    code_challenge_method: 'S256',
    state: state,
  });
  window.location.href = MCP_BASE + '/authorize?' + params.toString();
}

async function handleOAuthCallback() {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('code');
  const state = params.get('state');
  if (!code) return false;

  const savedState = sessionStorage.getItem('oauth_state');
  if (state && savedState && state !== savedState) {
    flash('OAuth state mismatch', false);
    return false;
  }

  const verifier = sessionStorage.getItem('pkce_verifier');
  const clientId = sessionStorage.getItem('oauth_client_id') || DASHBOARD_CLIENT_ID;

  const body = new URLSearchParams({
    grant_type: 'authorization_code',
    code: code,
    redirect_uri: REDIRECT_URI,
    client_id: clientId,
    code_verifier: verifier || '',
  });

  const r = await fetch(MCP_BASE + '/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body.toString(),
  });
  if (r.ok) {
    const data = await r.json();
    TOKEN = data.access_token;
    sessionStorage.setItem('access_token', TOKEN);
    if (data.refresh_token) sessionStorage.setItem('refresh_token', data.refresh_token);
    // Clean URL
    window.history.replaceState({}, '', REDIRECT_URI);
    return true;
  }
  const err = await r.json().catch(() => ({}));
  flash('Token exchange failed: ' + (err.error_description || err.error || r.statusText), false);
  return false;
}

function logout() {
  TOKEN = '';
  sessionStorage.removeItem('access_token');
  sessionStorage.removeItem('refresh_token');
  sessionStorage.removeItem('pkce_verifier');
  sessionStorage.removeItem('oauth_state');
  document.getElementById('conn-status').textContent = '';
  document.getElementById('conn-status').className = 'status';
  document.getElementById('token-display').style.display = 'none';
  document.getElementById('login-btn').style.display = '';
  document.getElementById('servers-container').innerHTML = '<div class="empty">Click Login to authenticate and manage your servers.</div>';
}

function copyToken() {
  navigator.clipboard.writeText(TOKEN).then(() => flash('Token copied', true));
}

function flash(msg, ok) {
  const el = document.getElementById('flash');
  el.textContent = msg;
  el.className = 'msg ' + (ok ? 'ok' : 'err');
  el.style.display = 'block';
  setTimeout(() => el.style.display = 'none', 3000);
}

async function api(method, path, body) {
  const opts = { method, headers: { 'Authorization': 'Bearer ' + TOKEN, 'Content-Type': 'application/json' } };
  if (body) opts.body = JSON.stringify(body);
  const r = await fetch(BASE + path, opts);
  const data = await r.json();
  if (!r.ok) throw new Error(data.detail || r.statusText);
  return data;
}

async function loadServers() {
  if (!TOKEN) return;
  try {
    const data = await api('GET', '/servers');
    document.getElementById('conn-status').textContent = 'Connected';
    document.getElementById('conn-status').className = 'status ok';
    document.getElementById('login-btn').style.display = 'none';
    document.getElementById('token-display').style.display = '';
    document.getElementById('token-preview').textContent = TOKEN.substring(0, 12) + '...';
    renderServers(data.servers);
  } catch (e) {
    document.getElementById('conn-status').textContent = 'Error: ' + e.message;
    document.getElementById('conn-status').className = 'status';
    flash(e.message, false);
  }
}

function renderServers(servers) {
  const c = document.getElementById('servers-container');
  if (!servers.length) { c.innerHTML = '<div class="empty">No servers available.</div>'; return; }
  c.innerHTML = servers.map(s => {
    const policyBadge = s.token_policy === 'user_provided'
      ? '<span class="badge user">user-provided</span>'
      : '<span class="badge shared">shared</span>';
    let tokenSection = '';
    if (s.token_policy === 'user_provided' && s.token_env_keys && s.token_env_keys.length) {
      const rows = s.token_env_keys.map(k => {
        const isSet = (s.tokens_set || []).includes(k);
        const statusHtml = isSet
          ? '<span class="token-status set">\\u2713</span>'
          : '<span class="token-status missing">not set</span>';
        return '<div class="token-row">' +
          '<label>' + k + statusHtml + '</label>' +
          '<input type="password" id="tok-' + s.name + '-' + k + '" placeholder="Enter token">' +
          '<button class="set-btn" onclick="setToken(\\'' + s.name + '\\',\\'' + k + '\\')">Set</button>' +
          '</div>';
      }).join('');
      tokenSection = '<div class="token-section">' + rows + '</div>';
    }
    return '<div class="server-card">' +
      '<div class="server-header">' +
        '<div><span class="server-name">' + s.display_name + '</span> ' + policyBadge +
        ' <span class="tools-count">' + s.tools_count + ' tools</span></div>' +
        '<label class="toggle"><input type="checkbox" ' + (s.enabled ? 'checked' : '') +
          ' onchange="toggleServer(\\'' + s.name + '\\', this.checked)"><span class="slider"></span></label>' +
      '</div>' +
      '<div class="server-desc">' + (s.description || '') + '</div>' +
      tokenSection +
      '</div>';
  }).join('');
}

async function toggleServer(name, on) {
  try {
    await api('POST', '/servers/' + name + '/' + (on ? 'enable' : 'disable'));
    flash(name + ' ' + (on ? 'enabled' : 'disabled'), true);
  } catch (e) { flash(e.message, false); }
}

async function setToken(server, key) {
  const input = document.getElementById('tok-' + server + '-' + key);
  const val = input.value.trim();
  if (!val) { flash('Token value is empty', false); return; }
  try {
    await api('POST', '/servers/' + server + '/token', { env_key: key, env_value: val });
    input.value = '';
    flash(key + ' set for ' + server, true);
    loadServers();  // refresh status
  } catch (e) { flash(e.message, false); }
}

// --- Auto-load on page visit ---
(async function init() {
  // Check for OAuth callback (code in URL)
  if (window.location.search.includes('code=')) {
    const ok = await handleOAuthCallback();
    if (ok) { await loadServers(); return; }
  }
  // Check for saved token
  const saved = sessionStorage.getItem('access_token');
  if (saved) {
    TOKEN = saved;
    try { await loadServers(); } catch (e) {
      // Token expired — clear and show login
      logout();
    }
  }
})();
</script>
</body>
</html>"""

# Create FastAPI app
app = FastAPI(
    title="MCPSubstrates",
    description="MCP servers across substrates",
    version="0.2.0",
)

# Include OAuth router
app.include_router(oauth_router)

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

    # Start MCP Streamable HTTP transport
    await start_mcp_transport()


@app.on_event("shutdown")
async def shutdown_event():
    """Tear down MCP transport."""
    await stop_mcp_transport()


@app.get("/")
async def root():
    """Root endpoint — platform info."""
    manager = get_manager()
    all_tools = manager.get_all_tools()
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
    user = validate_token(authorization, db)
    manager = get_manager()

    # All servers in DB
    db_servers = db.query(MCPServer).filter(MCPServer.enabled == True).all()

    # User's enabled servers (if authenticated)
    enabled_names = get_enabled_server_names(db, user) if user else []

    servers = []
    for s in db_servers:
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
        # For user_provided servers, indicate whether user has set tokens
        if user and s.token_policy == "user_provided":
            user_tokens = get_user_tokens(db, user, s.name)
            entry["has_tokens"] = len(user_tokens) > 0
            entry["tokens_set"] = list(user_tokens.keys())
        servers.append(entry)

    return {"servers": servers}


@app.post("/servers/{server_name}/enable")
async def enable_server(
    server_name: str,
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Enable a server namespace for the authenticated user."""
    user = validate_token(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    info = get_server_info(db, server_name)
    if not info:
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
    user = validate_token(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    info = get_server_info(db, server_name)
    if not info:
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
    user = validate_token(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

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
    authorization: str = Header(None),
    db: Session = Depends(get_db),
):
    """Delete all per-user tokens for a server."""
    user = validate_token(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        delete_user_tokens(db, user, server_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"status": "tokens_deleted", "server": server_name}


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard():
    """Web dashboard for server/namespace management."""
    return DASHBOARD_HTML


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
    user = validate_token(authorization, db)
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
                "inputSchema": t.input_schema,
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
        tool_arguments = params.get("arguments", {})

        # Check user has access to this tool's server
        server_name = manager.get_server_for_tool(tool_name)
        if not server_name:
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
            user_tokens = get_user_tokens(db, user, server_name)
            required_keys = [k.strip() for k in (db_server.token_env_keys or "").split(",") if k.strip()]
            missing = [k for k in required_keys if k not in user_tokens]
            if missing:
                raise HTTPException(
                    status_code=403,
                    detail=f"Missing required tokens for '{server_name}': {missing}. "
                           f"Set them via POST /servers/{server_name}/token or the dashboard.",
                )
            env_overrides = user_tokens

        logger.info(f"Routing {tool_name} -> {server_name}")

        # Call via subprocess (with per-user token overrides if applicable)
        result = await manager.call_tool(tool_name, tool_arguments, env_overrides=env_overrides)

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

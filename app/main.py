"""
MCPSubstrates Main Application

FastAPI app that proxies MCP tool calls to backend servers.
Discovery via subprocess JSON-RPC, per-user tool curation via DB.
"""

from fastapi import FastAPI, Request, HTTPException, Depends, Header
from fastapi.responses import JSONResponse, HTMLResponse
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
  .admin-panel { margin-top: 2rem; }
  .admin-panel h2 { font-size: 1rem; margin-bottom: .75rem; display: flex; align-items: center; gap: .5rem; }
  .badge-count { background: var(--red); color: #fff; font-size: .7rem; padding: .1rem .45rem;
    border-radius: 10px; font-weight: 700; }
  .req-card { background: var(--card); border: 1px solid var(--border); border-radius: 8px;
    padding: .75rem 1rem; margin-bottom: .5rem; display: flex; align-items: flex-start; gap: 1rem; }
  .req-info { flex: 1; }
  .req-email { font-weight: 600; font-size: .9rem; }
  .req-msg { color: var(--muted); font-size: .78rem; margin-top: .2rem; }
  .req-date { color: var(--muted); font-size: .72rem; margin-top: .2rem; }
  .req-actions { display: flex; gap: .4rem; flex-shrink: 0; }
  .btn-approve { background: var(--green); color: #fff; border: none; padding: .3rem .7rem;
    border-radius: 4px; cursor: pointer; font-size: .78rem; font-weight: 600; }
  .btn-reject { background: var(--red); color: #fff; border: none; padding: .3rem .7rem;
    border-radius: 4px; cursor: pointer; font-size: .78rem; font-weight: 600; }
  .req-status { font-size: .72rem; padding: .15rem .45rem; border-radius: 10px; font-weight: 600; }
  .req-status.approved { background: rgba(76,175,125,.15); color: var(--green); }
  .req-status.rejected { background: rgba(224,85,85,.15); color: var(--red); }
  .req-status.pending { background: rgba(224,154,85,.15); color: var(--orange); }
</style>
</head>
<body>

<h1>MCPSubstrates</h1>
<p class="tagline">MCP servers across substrates &mdash; manage your namespaces and tokens</p>

<div class="login-bar">
  <button id="login-btn" onclick="login()">Login</button>
  <span id="conn-status" class="status"></span>
  <span id="token-display" style="font-size:.75rem;color:var(--muted);margin-left:auto;display:none">
    <span id="admin-badge" style="display:none;background:var(--accent);color:#fff;font-size:.65rem;font-weight:700;padding:.15rem .5rem;border-radius:10px;margin-right:.5rem;letter-spacing:.04em">ADMIN</span>
    Token: <code id="token-preview"></code>
    <button onclick="copyToken()" style="background:var(--border);color:var(--text);border:none;padding:.2rem .4rem;border-radius:3px;cursor:pointer;font-size:.7rem;margin-left:.25rem">Copy</button>
    <button onclick="logout()" style="background:var(--red);color:#fff;border:none;padding:.2rem .4rem;border-radius:3px;cursor:pointer;font-size:.7rem;margin-left:.25rem">Logout</button>
  </span>
</div>

<div id="servers-container" class="servers">
  <div class="empty">Click Login to authenticate and manage your servers.</div>
</div>

<div id="admin-panel" class="admin-panel" style="display:none">
  <h2>&#9881; Admin Panel &mdash; Access Requests <span id="pending-badge" class="badge-count" style="display:none"></span></h2>
  <div id="requests-container"><div class="empty">No access requests yet. When someone outside the allowlist tries to register, their request will appear here.</div></div>
</div>

<div id="flash" class="msg" style="display:none"></div>

<script>
const BASE = window.location.origin;
const MCP_BASE = BASE;  // OAuth endpoints are at domain root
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
    const [serversData, meData] = await Promise.all([
      api('GET', '/servers'),
      api('GET', '/me'),
    ]);
    document.getElementById('conn-status').textContent = 'Connected';
    document.getElementById('conn-status').className = 'status ok';
    document.getElementById('login-btn').style.display = 'none';
    document.getElementById('token-display').style.display = '';
    document.getElementById('token-preview').textContent = TOKEN.substring(0, 12) + '...';
    // Show admin badge in top bar if user is admin
    const adminBadge = document.getElementById('admin-badge');
    if (adminBadge) adminBadge.style.display = meData.is_admin ? '' : 'none';
    renderServers(serversData.servers);
    if (meData.is_admin) loadAdminPanel();
  } catch (e) {
    document.getElementById('conn-status').textContent = 'Error: ' + e.message;
    document.getElementById('conn-status').className = 'status';
    flash(e.message, false);
  }
}

async function loadAdminPanel() {
  try {
    const data = await api('GET', '/admin/requests');
    const panel = document.getElementById('admin-panel');
    panel.style.display = '';
    const pending = data.requests.filter(r => r.status === 'pending');
    const badge = document.getElementById('pending-badge');
    if (pending.length > 0) {
      badge.textContent = pending.length;
      badge.style.display = '';
    } else {
      badge.style.display = 'none';
    }
    const c = document.getElementById('requests-container');
    if (!data.requests.length) {
      c.innerHTML = '<div class="empty">No access requests yet.</div>';
      return;
    }
    c.innerHTML = data.requests.map(r => {
      const date = r.created_at ? new Date(r.created_at).toLocaleDateString() : '';
      const actions = r.status === 'pending'
        ? '<div class="req-actions">' +
            '<button class="btn-approve" onclick="approveRequest(' + r.id + ')">Approve</button>' +
            '<button class="btn-reject" onclick="rejectRequest(' + r.id + ')">Reject</button>' +
          '</div>'
        : '<span class="req-status ' + r.status + '">' + r.status + '</span>';
      return '<div class="req-card">' +
        '<div class="req-info">' +
          '<div class="req-email">' + r.email + '</div>' +
          (r.message ? '<div class="req-msg">' + r.message + '</div>' : '') +
          '<div class="req-date">' + date + '</div>' +
        '</div>' +
        actions +
        '</div>';
    }).join('');
  } catch (e) {
    // Not admin or error — hide panel silently
  }
}

async function approveRequest(id) {
  try {
    const data = await api('POST', '/admin/requests/' + id + '/approve');
    flash(data.email + ' approved', true);
    loadAdminPanel();
  } catch (e) { flash(e.message, false); }
}

async function rejectRequest(id) {
  if (!confirm('Reject this request?')) return;
  try {
    const data = await api('POST', '/admin/requests/' + id + '/reject');
    flash(data.email + ' rejected', true);
    loadAdminPanel();
  } catch (e) { flash(e.message, false); }
}

function renderServers(servers) {
  const c = document.getElementById('servers-container');
  if (!servers.length) { c.innerHTML = '<div class="empty">No servers available.</div>'; return; }
  // Sort: enabled first, then alphabetical within each group
  servers.sort((a, b) => {
    if (a.enabled !== b.enabled) return a.enabled ? -1 : 1;
    return a.display_name.localeCompare(b.display_name);
  });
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
    // OAuth connect button for servers with oauth_provider
    if (s.oauth_provider === 'google') {
      const accounts = s.connected_accounts || [];
      let accountsHtml = '';
      if (accounts.length > 0) {
        accountsHtml = '<div style="margin-bottom:.5rem">' +
          accounts.map(a =>
            '<div style="display:flex;align-items:center;gap:.5rem;margin-bottom:.25rem">' +
              '<span style="color:var(--green);font-size:.8rem">\\u2713</span>' +
              '<span style="font-size:.8rem;font-family:monospace;color:var(--text)">' + a + '</span>' +
              (s.google_features ? googleFeatureButtons(a, s.google_features[a]) : '') +
              '<button class="set-btn" style="background:var(--red);font-size:.7rem;padding:.15rem .4rem" ' +
                'onclick="disconnectAccount(\\'' + s.name + '\\',\\'' + a + '\\')">Disconnect</button>' +
            '</div>'
          ).join('') +
          '</div>';
      }
      const addBtn = '<button class="set-btn" style="background:#4285f4;padding:.35rem .8rem;font-size:.8rem" ' +
        'onclick="connectGoogle(\\'' + s.name + '\\')">' +
        (accounts.length > 0 ? 'Connect or reconnect a Google account' : 'Connect a Google account') +
        '</button>';
      tokenSection = '<div class="token-section">' + accountsHtml + addBtn + '</div>' + tokenSection;
    }
    // Disabled servers: collapsed card (just header + toggle, no details)
    if (!s.enabled) {
      return '<div class="server-card" style="opacity:.55">' +
        '<div class="server-header" style="margin-bottom:0">' +
          '<div><span class="server-name">' + s.display_name + '</span> ' + policyBadge +
          ' <span class="tools-count">' + s.tools_count + ' tools</span></div>' +
          '<label class="toggle"><input type="checkbox" ' +
            'onchange="toggleServer(\\'' + s.name + '\\', this.checked)"><span class="slider"></span></label>' +
        '</div>' +
        '</div>';
    }
    return '<div class="server-card">' +
      '<div class="server-header">' +
        '<div><span class="server-name">' + s.display_name + '</span> ' + policyBadge +
        ' <span class="tools-count">' + s.tools_count + ' tools</span></div>' +
        '<label class="toggle"><input type="checkbox" checked' +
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

function googleFeatureButtons(account, connected) {
  const granted = new Set(connected || []);
  return Object.entries({ calendar_read: 'Calendar read', calendar_owned_write: 'Calendar event creation', photos_picker: 'Photos Picker' })
    .map(([feature, label]) => granted.has(feature)
      ? '<span class="token-status set">' + label + ' connected</span>'
      : '<button type="button" class="set-btn" data-google-feature="' + feature +
        '" data-google-account="' + encodeURIComponent(account) + '">Connect ' + label + '</button>')
    .join('');
}

document.addEventListener('click', async event => {
  const button = event.target.closest?.('button[data-google-feature]');
  if (!button) return;
  button.disabled = true;
  try {
    const result = await api('POST', '/servers/iris/oauth/start', {
      feature: button.dataset.googleFeature,
      account: decodeURIComponent(button.dataset.googleAccount)
    });
    window.location.href = result.authorization_url;
  } catch (error) {
    flash(error.message, false);
    button.disabled = false;
  }
});

function connectGoogle(serverName) {
  if (!TOKEN) { flash('Please log in first', false); return; }
  // Redirect to the Google OAuth start endpoint, passing our bearer token as a query param
  window.location.href = BASE + '/servers/' + serverName + '/oauth/start?token=' + encodeURIComponent(TOKEN);
}

async function disconnectAccount(server, account) {
  if (!confirm('Disconnect ' + account + ' from ' + server + '?')) return;
  try {
    await api('DELETE', '/servers/' + server + '/token?account=' + encodeURIComponent(account));
    flash(account + ' disconnected', true);
    loadServers();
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
  // Check for Google OAuth result flash
  const params = new URLSearchParams(window.location.search);
  if (params.get('oauth_success')) {
    const email = params.get('google_email');
    window.history.replaceState({}, '', REDIRECT_URI);
    setTimeout(() => flash('Google account updated' + (email ? ': ' + email : '') + '!', true), 500);
  }
  if (params.get('oauth_error')) {
    const err = params.get('oauth_error');
    window.history.replaceState({}, '', REDIRECT_URI);
    setTimeout(() => flash('Google OAuth error: ' + err, false), 500);
  }
  // Check for MCPSubstrates OAuth callback (code in URL)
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

# Include Google OAuth flow (iris / Google Drive)
app.include_router(google_oauth_router)

# Login / register routes (user identity gate for OAuth authorize flow)
app.include_router(login_router)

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
        tool_arguments = params.get("arguments", {})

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

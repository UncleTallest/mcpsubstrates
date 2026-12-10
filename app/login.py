"""
MCPSubstrates Login — user identity gate for the OAuth authorize flow.

When oauth_provider.authorize() needs to identify the user, it stores the pending
OAuth params and redirects here. We:
  1. Serve a login / register form
  2. On POST: validate credentials, look up the pending auth, issue a real OAuthAuthCode
     bound to the authenticated user, redirect back to the client's redirect_uri.

Access control:
  - ALLOWED_EMAILS env var (comma-separated): immediate gate for known addresses.
  - AccessRequest table: approved rows are equivalent to being on the allowlist.
    Admins approve via the dashboard — no env var editing needed for new users.
  - Unrecognised emails see a "Request Access" form instead of a password field.

Rate limiting:
  - 5 failed login attempts per IP per 10 minutes → 429.
  - In-memory sliding window; resets on server restart (acceptable for single-process).

First registered user becomes admin (is_admin=True). No separate config needed.
"""

import html
import os
import secrets
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from .database import get_db, User, OAuthAuthCode, AccessRequest

router = APIRouter(tags=["login"])

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

# ---------------------------------------------------------------------------
# Rate limiting — sliding window per IP, failures only
# ---------------------------------------------------------------------------
_failed_attempts: dict[str, list[float]] = {}
RATE_LIMIT_WINDOW = 600   # 10 minutes
RATE_LIMIT_MAX = 5        # max failures before lockout


def _check_rate_limit(ip: str) -> bool:
    """Return True if the IP is within limits, False if it should be blocked."""
    now = time.time()
    window = [t for t in _failed_attempts.get(ip, []) if now - t < RATE_LIMIT_WINDOW]
    _failed_attempts[ip] = window
    return len(window) < RATE_LIMIT_MAX


def _record_failure(ip: str):
    now = time.time()
    _failed_attempts.setdefault(ip, []).append(now)


def _clear_failures(ip: str):
    _failed_attempts.pop(ip, None)


# ---------------------------------------------------------------------------
# Pending auth store (in-memory, single-process)
# Same pattern as google_oauth.py _pending_auths — short-lived, no DB needed.
# ---------------------------------------------------------------------------
_pending_auths: dict[str, dict] = {}

PENDING_TTL = 600    # 10 minutes
AUTH_CODE_TTL = 300  # 5 minutes


def store_pending_auth(params: dict) -> str:
    """Store OAuth authorization params and return a session ID for the login URL."""
    _cleanup_expired()
    session_id = secrets.token_urlsafe(24)
    _pending_auths[session_id] = {**params, "created_at": time.time()}
    return session_id


def pop_pending_auth(session_id: str) -> dict | None:
    """Retrieve and remove a pending auth. Returns None if missing or expired."""
    pending = _pending_auths.pop(session_id, None)
    if not pending:
        return None
    if time.time() - pending["created_at"] > PENDING_TTL:
        return None
    return pending


def _cleanup_expired():
    now = time.time()
    expired = [k for k, v in _pending_auths.items() if now - v["created_at"] > PENDING_TTL]
    for k in expired:
        del _pending_auths[k]


# ---------------------------------------------------------------------------
# Allowlist helpers
# ---------------------------------------------------------------------------

def _env_allowlist() -> set[str]:
    """Emails from the ALLOWED_EMAILS env var (comma-separated, lowercased)."""
    raw = os.getenv("ALLOWED_EMAILS", "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_email_allowed(email: str, db: Session) -> bool:
    """True if the email is on the env allowlist OR has an approved AccessRequest."""
    email = email.lower()
    if email in _env_allowlist():
        return True
    req = db.query(AccessRequest).filter(
        AccessRequest.email == email,
        AccessRequest.status == "approved",
    ).first()
    return req is not None


# ---------------------------------------------------------------------------
# HTML templates
# ---------------------------------------------------------------------------

_BASE_STYLE = """
  :root {
    --bg: #0f1117; --card: #1a1d27; --border: #2a2d3a; --text: #e1e4ed;
    --muted: #8b8fa3; --accent: #6c8cff; --accent-dim: #3d5199;
    --green: #4caf7d; --red: #e05555;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: var(--bg); color: var(--text);
    display: flex; align-items: center; justify-content: center;
    min-height: 100vh; padding: 1rem;
  }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 2rem; width: 100%; max-width: 400px;
  }
  h1 { font-size: 1.25rem; margin-bottom: .25rem; }
  .sub { color: var(--muted); font-size: .85rem; margin-bottom: 1.75rem; }
  label { display: block; font-size: .8rem; color: var(--muted); margin-bottom: .35rem; margin-top: 1rem; }
  input[type=email], input[type=password], textarea {
    width: 100%; background: var(--bg); border: 1px solid var(--border);
    color: var(--text); padding: .5rem .75rem; border-radius: 6px; font-size: .9rem;
  }
  textarea { resize: vertical; min-height: 80px; font-family: inherit; }
  input:focus, textarea:focus { outline: none; border-color: var(--accent); }
  .btn {
    display: block; width: 100%; margin-top: 1.5rem; padding: .6rem;
    background: var(--accent); color: #fff; border: none; border-radius: 6px;
    font-size: .95rem; font-weight: 600; cursor: pointer;
  }
  .btn:hover { background: var(--accent-dim); }
  .btn.secondary { background: var(--border); color: var(--text); }
  .btn.secondary:hover { background: #3a3d4a; }
  .alert {
    margin-top: 1rem; padding: .5rem .75rem; border-radius: 6px; font-size: .82rem;
  }
  .alert.error { background: rgba(224,85,85,.12); border: 1px solid rgba(224,85,85,.3); color: var(--red); }
  .alert.success { background: rgba(76,175,125,.12); border: 1px solid rgba(76,175,125,.3); color: var(--green); }
  .toggle { margin-top: 1rem; text-align: center; font-size: .82rem; color: var(--muted); }
  .toggle a { color: var(--accent); cursor: pointer; text-decoration: none; }
"""

_LOGIN_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MCPSubstrates — Sign In</title>
<style>{style}</style>
<link rel="stylesheet" href="/assets/shell-theme.css">
<script src="/assets/shell-theme.js"></script>
</head>
<body>
<div class="card">
  <div class="auth-heading"><h1>MCPSubstrates</h1><button type="button" class="shell-theme-toggle" aria-label="Day mode" aria-pressed="false">◐</button></div>
  <p class="sub" id="subtitle">{subtitle}</p>
  {alert_html}
  <form method="post" action="/login">
    <input type="hidden" name="session" value="{session}">
    <input type="hidden" name="mode" id="mode-field" value="{mode}">
    <label for="email">Email</label>
    <input type="email" id="email" name="email" required autocomplete="email"
           autofocus value="{email}">
    <label for="password">Password</label>
    <input type="password" id="password" name="password" required
           autocomplete="{autocomplete}">
    <button class="btn" type="submit" id="submit-btn">{submit_label}</button>
  </form>
  <p class="toggle" id="toggle-login"{hide_login}>New here? <a href="{request_href}">Request access</a>
    &middot; Already approved? <a href="#" data-toggle-mode>Create your account</a></p>
  <p class="toggle" id="toggle-register"{hide_register}>Already have an account? <a href="#" data-toggle-mode>Sign in instead</a>
    &middot; Not approved yet? <a href="{request_href}">Request access</a></p>
</div>
<script>
function toggleMode() {{
  const field = document.getElementById('mode-field');
  field.value = field.value === 'login' ? 'register' : 'login';
  const isLogin = field.value === 'login';
  document.getElementById('subtitle').textContent = isLogin
    ? 'Sign in to connect your tools' : 'Create your account';
  document.getElementById('submit-btn').textContent = isLogin ? 'Sign in' : 'Create account';
  document.querySelector('[name=password]').setAttribute('autocomplete',
    isLogin ? 'current-password' : 'new-password');
  document.getElementById('toggle-login').hidden = !isLogin;
  document.getElementById('toggle-register').hidden = isLogin;
}}
document.querySelectorAll('[data-toggle-mode]').forEach(link =>
  link.addEventListener('click', event => {{ event.preventDefault(); toggleMode(); }}));
</script>
</body>
</html>"""

_REQUEST_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MCPSubstrates — Request Access</title>
<style>{style}</style>
<link rel="stylesheet" href="/assets/shell-theme.css">
<script src="/assets/shell-theme.js"></script>
</head>
<body>
<div class="card">
  <div class="auth-heading"><h1>MCPSubstrates</h1><button type="button" class="shell-theme-toggle" aria-label="Day mode" aria-pressed="false">◐</button></div>
  <p class="sub">Request access to connect your tools</p>
  {alert_html}
  <form method="post" action="/request-access">
    <input type="hidden" name="session" value="{session}">
    <label for="email">Email</label>
    <input type="email" id="email" name="email" required autocomplete="email"
           autofocus value="{email}">
    <label for="message">Why do you need access? <span style="color:var(--muted)">(optional)</span></label>
    <textarea id="message" name="message" placeholder="Briefly describe your use case...">{message}</textarea>
    <button class="btn" type="submit">Request Access</button>
  </form>
  <p class="toggle">Already approved or have an account? <a href="{login_href}">Sign in or create your account</a></p>
</div>
</body>
</html>"""

_REQUEST_SENT_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MCPSubstrates — Request Sent</title>
<style>{style}</style>
<link rel="stylesheet" href="/assets/shell-theme.css">
<script src="/assets/shell-theme.js"></script>
</head>
<body>
<div class="card">
  <div class="auth-heading"><h1>MCPSubstrates</h1><button type="button" class="shell-theme-toggle" aria-label="Day mode" aria-pressed="false">◐</button></div>
  <p class="sub">Request received</p>
  <div class="alert success">
    Your request has been submitted. Requests are approved by hand, so this can take a while;
    you'll hear back when it's done.
  </div>
  <p style="margin-top:1.5rem;font-size:.85rem;color:var(--muted)">
    Once approved, connect again from your app (or open the dashboard and choose Login), then choose
    <em>Create your account</em> and use this same email address.
  </p>
</div>
</body>
</html>"""


def _esc(value) -> str:
    """Escape any value placed into these pages (URL parameters and form fields are attacker-controlled)."""
    return html.escape(str(value or ""), quote=True)


def _alert(alert: str, alert_type: str) -> str:
    kind = alert_type if alert_type in ("error", "success") else "error"
    return f'<div class="alert {kind}">{_esc(alert)}</div>' if alert else ""


def _page_href(path: str, session: str, email: str = "") -> str:
    params = {"session": session or ""}
    if email:
        params["email"] = email
    return _esc(f"{path}?{urlencode(params)}")


def _render_login(session: str, mode: str = "login", alert: str = "",
                  alert_type: str = "error", email: str = "") -> str:
    mode = "register" if mode == "register" else "login"
    is_login = mode == "login"
    return _LOGIN_HTML.format(
        style=_BASE_STYLE,
        session=_esc(session),
        mode=mode,
        subtitle="Sign in to connect your tools" if is_login else "Create your account",
        alert_html=_alert(alert, alert_type),
        email=_esc(email),
        autocomplete="current-password" if is_login else "new-password",
        submit_label="Sign in" if is_login else "Create account",
        request_href=_page_href("/request-access", session, email),
        hide_login="" if is_login else " hidden",
        hide_register=" hidden" if is_login else "",
    )


def _render_request(session: str, alert: str = "", alert_type: str = "error",
                    email: str = "", message: str = "") -> str:
    return _REQUEST_HTML.format(
        style=_BASE_STYLE,
        session=_esc(session),
        alert_html=_alert(alert, alert_type),
        email=_esc(email),
        message=_esc(message),
        login_href=_page_href("/login", session),
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/login", response_class=HTMLResponse)
async def login_page(session: str = ""):
    return _render_login(session=session)


@router.post("/login")
async def login_submit(request: Request, db: Session = Depends(get_db)):
    ip = request.client.host or "unknown"
    form = await request.form()
    session_id = form.get("session", "")
    mode = form.get("mode", "login")
    email = (form.get("email") or "").strip().lower()
    password = form.get("password") or ""

    def error(msg: str, status: int = 400):
        html = _render_login(session=session_id, mode=mode, alert=msg, email=email)
        return HTMLResponse(html, status_code=status)

    if mode not in ("login", "register"):
        mode = "login"

    if not email or not password:
        return error("Email and password are required.")

    # --- Rate limit check ---
    if not _check_rate_limit(ip):
        return error("Too many failed attempts. Please wait 10 minutes and try again.", 429)

    # --- Consume the pending auth ---
    pending = pop_pending_auth(session_id)
    if not pending:
        return error(
            "Authorization session expired or invalid. "
            "Close this tab and start a new connection from the app you were using."
        )

    # --- Register path ---
    if mode == "register":
        # Check allowlist before doing anything
        if not is_email_allowed(email, db):
            # Put pending auth back so the request-access flow can use it
            _pending_auths[session_id] = {**pending, "created_at": time.time()}
            return RedirectResponse(
                url="/request-access?" + urlencode({"session": session_id, "email": email}),
                status_code=303,
            )

        existing = db.query(User).filter(User.email == email).first()
        if existing:
            _pending_auths[session_id] = {**pending, "created_at": time.time()}
            _record_failure(ip)
            return error("An account with that email already exists. Sign in instead.")

        # First user ever → admin
        is_first = db.query(User).count() == 0
        user = User(
            email=email,
            password_hash=pwd_context.hash(password),
            is_admin=is_first,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        _clear_failures(ip)

    # --- Login path ---
    else:
        user = db.query(User).filter(User.email == email).first()
        if not user or not user.password_hash:
            _record_failure(ip)
            _pending_auths[session_id] = {**pending, "created_at": time.time()}
            return error("No account found for that email. If you've been approved, choose Create your account; "
                         "otherwise, request access.")
        if not pwd_context.verify(password, user.password_hash):
            _record_failure(ip)
            _pending_auths[session_id] = {**pending, "created_at": time.time()}
            return error("Incorrect password.")
        _clear_failures(ip)

    # --- Issue the real auth code, bound to this user ---
    code = secrets.token_urlsafe(32)
    expires = datetime.utcnow() + timedelta(seconds=AUTH_CODE_TTL)
    auth_code = OAuthAuthCode(
        code=code,
        client_id=pending["client_id"],
        user_id=user.id,
        redirect_uri=pending["redirect_uri"],
        redirect_uri_provided_explicitly=pending.get("redirect_uri_provided_explicitly", True),
        code_challenge=pending["code_challenge"],
        scopes=pending.get("scopes", ""),
        resource=pending.get("resource"),
        expires_at=expires,
    )
    db.add(auth_code)
    db.commit()

    # Redirect back to the OAuth client (Claude) with the code
    redirect_uri = pending["redirect_uri"]
    state = pending.get("state")
    params = {"code": code}
    if state:
        params["state"] = state
    return RedirectResponse(url=f"{redirect_uri}?{urlencode(params)}", status_code=303)


@router.get("/request-access", response_class=HTMLResponse)
async def request_access_page(request: Request):
    session = request.query_params.get("session", "")
    email = request.query_params.get("email", "")
    return _render_request(session=session, email=email)


@router.post("/request-access")
async def request_access_submit(request: Request, db: Session = Depends(get_db)):
    ip = request.client.host or "unknown"
    form = await request.form()
    session_id = form.get("session", "")
    email = (form.get("email") or "").strip().lower()
    message = (form.get("message") or "").strip()

    def error(msg: str):
        return HTMLResponse(
            _render_request(session=session_id, alert=msg, email=email, message=message),
            status_code=400,
        )

    if not email:
        return error("Email is required.")

    # Rate limit applies here too
    if not _check_rate_limit(ip):
        return error("Too many attempts. Please wait 10 minutes.")

    # Check if already a user
    if db.query(User).filter(User.email == email).first():
        return error("An account already exists for that email. Sign in instead.")

    # Check for existing request
    existing_req = db.query(AccessRequest).filter(AccessRequest.email == email).first()
    if existing_req:
        if existing_req.status == "approved":
            # Already approved — redirect back to login/register
            return RedirectResponse(url="/login?" + urlencode({"session": session_id}), status_code=303)
        if existing_req.status == "pending":
            return HTMLResponse(
                _render_request(
                    session=session_id,
                    alert="A request for that email is already pending. The admin will be in touch.",
                    alert_type="success",
                    email=email,
                ),
                status_code=200,
            )
        # Rejected — allow re-request (update the record)
        existing_req.message = message
        existing_req.status = "pending"
        existing_req.created_at = datetime.utcnow()
        existing_req.reviewed_at = None
        existing_req.reviewed_by = None
        db.commit()
    else:
        req = AccessRequest(email=email, message=message or None, status="pending")
        db.add(req)
        db.commit()

    return HTMLResponse(_REQUEST_SENT_HTML.format(style=_BASE_STYLE), status_code=200)

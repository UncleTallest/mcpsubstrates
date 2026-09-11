"""
Google OAuth Flow for MCPSubstrates

Handles the Google OAuth consent flow so users can click "Connect Google Drive"
on the dashboard instead of manually generating and pasting refresh tokens.

Flow:
  1. User clicks "Connect Google Drive" on dashboard
  2. Dashboard JS hits GET /servers/iris/oauth/start?token=<bearer>
  3. Server creates a pending-auth nonce, redirects to Google consent
  4. Google calls back to GET /servers/iris/oauth/callback?code=...&state=<nonce>
  5. Server exchanges code for tokens, stores GOOGLE_REFRESH_TOKEN as UserServerToken
  6. Redirects user back to dashboard with a success flash

GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET come from the operator's .env (shared
app credentials). Only GOOGLE_REFRESH_TOKEN is per-user.
"""

import os
import secrets
import time
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Request, HTTPException, Depends, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .database import get_db, User, OAuthAccessToken
from .registry import set_user_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/servers/iris/oauth", tags=["google-oauth"])

# In-memory pending auth store: nonce -> {user_id, created_at}
# Short-lived (10 min expiry), cleared on use. Fine for a small deployment.
_pending_auths: dict[str, dict] = {}

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
# 2026-09-11: added auth/spreadsheets for the Iris Sheets backend (originally
# added 2026-08-28, lost to a file-rollback -- see iris's backends/types.ts
# header). Enabling the Sheets API in the Cloud project isn't enough on its
# own -- this scope also has to be requested at consent, or Sheets calls 400.
# Existing connected accounts need to re-run /servers/iris/oauth/start to
# pick this up; it won't retroactively apply to already-issued tokens.
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/userinfo.email",
]


def _get_redirect_uri(request: Request) -> str:
    """Build the callback URI from the incoming request's origin."""
    # Use X-Forwarded headers if behind Caddy, otherwise request.base_url
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.url.netloc)
    return f"{scheme}://{host}/servers/iris/oauth/callback"


def _get_dashboard_url(request: Request) -> str:
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.url.netloc)
    return f"{scheme}://{host}/dashboard"


def _resolve_user_from_token(token: str, db: Session) -> User | None:
    """Look up the MCPSubstrates user from a bearer token."""
    # Try new SDK tokens
    from .oauth_provider import MCPSubstratesOAuthProvider
    import asyncio

    provider = MCPSubstratesOAuthProvider()

    # Check SDK tokens table
    from .database import OAuthAccessToken as SDKToken
    sdk = db.query(SDKToken).filter(SDKToken.token == token).first()
    if sdk and sdk.user_id:
        now_ts = int(time.time())
        if sdk.expires_at and sdk.expires_at < now_ts:
            return None
        return db.query(User).filter(User.id == sdk.user_id).first()

    # Check legacy tokens
    from .database import OAuthToken
    legacy = db.query(OAuthToken).filter(OAuthToken.access_token == token).first()
    if legacy and legacy.user_id:
        return db.query(User).filter(User.id == legacy.user_id).first()

    return None


def _cleanup_expired():
    """Remove expired pending auths."""
    now = time.time()
    expired = [k for k, v in _pending_auths.items() if now - v["created_at"] > 600]
    for k in expired:
        del _pending_auths[k]


@router.get("/start")
async def start_google_oauth(
    request: Request,
    token: str = Query(..., description="MCPSubstrates bearer token"),
    db: Session = Depends(get_db),
):
    """
    Initiate Google OAuth consent flow.
    Called from the dashboard JS with the user's bearer token as a query param
    (since the redirect to Google can't carry an Authorization header).
    """
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID not configured on server")

    # Resolve user from token
    user = _resolve_user_from_token(token, db)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # Create a nonce to track this auth attempt
    _cleanup_expired()
    nonce = secrets.token_urlsafe(32)
    _pending_auths[nonce] = {"user_id": user.id, "created_at": time.time()}

    redirect_uri = _get_redirect_uri(request)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",  # Force consent to always get refresh_token
        "state": nonce,
    }

    google_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    logger.info(f"Starting Google OAuth for user {user.email} (nonce={nonce[:8]}...)")
    return RedirectResponse(url=google_url)


@router.get("/callback")
async def google_oauth_callback(
    request: Request,
    code: str = Query(None),
    state: str = Query(None),
    error: str = Query(None),
    db: Session = Depends(get_db),
):
    """
    Google OAuth callback. Exchanges the auth code for tokens and stores
    GOOGLE_REFRESH_TOKEN as a UserServerToken for the user.
    """
    dashboard_url = _get_dashboard_url(request)

    if error:
        logger.warning(f"Google OAuth error: {error}")
        return RedirectResponse(url=f"{dashboard_url}?oauth_error={error}")

    if not code or not state:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=missing_params")

    # Look up the pending auth
    pending = _pending_auths.pop(state, None)
    if not pending:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=invalid_state")

    if time.time() - pending["created_at"] > 600:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=expired")

    user = db.query(User).filter(User.id == pending["user_id"]).first()
    if not user:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=user_not_found")

    # Exchange code for tokens
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    redirect_uri = _get_redirect_uri(request)

    import httpx
    async with httpx.AsyncClient() as client:
        resp = await client.post(GOOGLE_TOKEN_URL, data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        })

    if resp.status_code != 200:
        error_data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        error_msg = error_data.get("error_description", error_data.get("error", "token_exchange_failed"))
        logger.error(f"Google token exchange failed: {resp.status_code} {error_msg}")
        return RedirectResponse(url=f"{dashboard_url}?oauth_error={error_msg}")

    tokens = resp.json()
    refresh_token = tokens.get("refresh_token")
    access_token = tokens.get("access_token")

    if not refresh_token:
        logger.error("Google did not return a refresh_token — user may have already authorized without prompt=consent")
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=no_refresh_token")

    # Fetch the Google account's email to use as account_label
    google_email = None
    if access_token:
        async with httpx.AsyncClient() as client2:
            userinfo_resp = await client2.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if userinfo_resp.status_code == 200:
                google_email = userinfo_resp.json().get("email")
                logger.info(f"Google account email: {google_email}")

    if not google_email:
        logger.warning("Could not fetch Google email — storing token without account_label")

    # Store GOOGLE_REFRESH_TOKEN as a UserServerToken for iris,
    # keyed by the Google account email so multiple accounts coexist
    try:
        set_user_token(db, user, "iris", "GOOGLE_REFRESH_TOKEN", refresh_token,
                       account_label=google_email)
    except ValueError as e:
        logger.error(f"Failed to store token: {e}")
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=storage_failed")

    label = google_email or "unknown"
    logger.info(f"Google Drive connected for {user.email} (Google account: {label})")
    return RedirectResponse(url=f"{dashboard_url}?oauth_success=google_drive&google_email={label}")

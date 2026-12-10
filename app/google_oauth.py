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
import httpx
from urllib.parse import urlencode

from fastapi import APIRouter, Request, HTTPException, Depends, Header, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from pydantic import BaseModel

from .database import get_db, User, OAuthAccessToken
from .google_grants import (
    FEATURE_STATE_PREFIX, consume_feature_state, find_google_token,
    refresh_token_value, save_verified_grant, store_feature_state, verified_scopes,
)
from .google_scopes import FEATURE_SCOPES, granted_scopes, request_scopes, required_offline_scopes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/servers/iris/oauth", tags=["google-oauth"])

# In-memory pending auth store: nonce -> {user_id, created_at}
# Short-lived (10 min expiry), cleared on use. Fine for a small deployment.
_pending_auths: dict[str, dict] = {}

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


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
    return prepare_google_consent(request, token, db)


class GoogleConsentRequest(BaseModel):
    feature: str
    account: str


@router.post("/start")
async def start_google_feature(
    request: Request,
    consent: GoogleConsentRequest,
    authorization: str = Header(""),
    db: Session = Depends(get_db),
):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    redirect = prepare_google_consent(request, token, db, consent.feature, consent.account)
    return {"authorization_url": redirect.headers["location"]}


def prepare_google_consent(request: Request, token: str, db: Session,
                           feature: str | None = None, account: str | None = None):
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID not configured on server")

    # Resolve user from token
    user = _resolve_user_from_token(token, db)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    if feature is not None and feature not in FEATURE_SCOPES:
        raise HTTPException(status_code=400, detail="Unknown Google feature")
    if feature and not account:
        raise HTTPException(status_code=400, detail="Choose a connected Google account")
    if account:
        linked = find_google_token(db, user.id, account.strip())
        if linked is None:
            raise HTTPException(status_code=404, detail="Google account is not connected")
        account = linked.account_label

    if request.query_params.get("release_check") == "1" and not user.is_admin:
        raise HTTPException(status_code=403, detail="Deployment verification requires an admin")

    # Versioned state keeps new reconnects on this service while callbacks
    # from the previous authorization service finish on their original route.
    nonce = store_feature_state(db, user.id, feature or "base_connect", account or "")

    redirect_uri = _get_redirect_uri(request)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(sorted(request_scopes(feature))),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "select_account" if feature else "consent",
        "state": nonce,
    }

    if account:
        params["login_hint"] = account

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

    if not state or (not code and not error):
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=missing_params")

    # Look up the pending auth
    pending = (consume_feature_state(db, state) if state.startswith(FEATURE_STATE_PREFIX)
               else _pending_auths.pop(state, None))
    if not pending:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=invalid_state")

    if error:
        detail = urlencode({"oauth_error": "access_denied" if error == "access_denied" else "google_consent_failed"})
        return RedirectResponse(url=f"{dashboard_url}?{detail}")

    if "created_at" in pending and time.time() - pending["created_at"] > 600:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=expired")

    user = db.query(User).filter(User.id == pending["user_id"]).first()
    if not user:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=user_not_found")

    # Exchange code for tokens
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    redirect_uri = _get_redirect_uri(request)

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

    if not access_token:
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=no_access_token")

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            info = await client.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
            if info.status_code != 200:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=unverified_google_account")
            identity = info.json()
            google_email = identity.get("email")
            if not isinstance(google_email, str) or not google_email or identity.get("verified_email") is not True:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=unverified_google_account")

            target = pending.get("account")
            if target and target.casefold() != google_email.casefold():
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=wrong_google_account")

            existing = find_google_token(db, user.id, google_email)
            if target and existing is None:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=account_disconnected")
            expected_token = existing.env_value if existing else None
            required = required_offline_scopes(pending.get("feature"), verified_scopes(db, existing))
            grants = granted_scopes(tokens)
            if not required.issubset(grants):
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=scopes_not_granted")

            if not refresh_token:
                if existing is None:
                    return RedirectResponse(url=f"{dashboard_url}?oauth_error=no_refresh_token")
                # A one-time code can grant a scope without upgrading the stored
                # offline credential. Ask Google what the stored credential can refresh.
                payload = {
                    "grant_type": "refresh_token", "refresh_token": refresh_token_value(existing),
                    "client_id": client_id, "client_secret": client_secret,
                }
                refreshed = await client.post(GOOGLE_TOKEN_URL, data=payload)
                refresh_result = refreshed.json() if refreshed.status_code == 200 else {}
                grants = granted_scopes(refresh_result) if refresh_result.get("access_token") else frozenset()
                if not required.issubset(grants):
                    return RedirectResponse(url=f"{dashboard_url}?oauth_error=offline_scope_not_granted")

            save_verified_grant(db, user.id, google_email, existing, expected_token, refresh_token, grants)
    except (ValueError, SQLAlchemyError, httpx.RequestError):
        db.rollback()
        logger.warning("Google OAuth could not verify or store the account grant")
        return RedirectResponse(url=f"{dashboard_url}?oauth_error=storage_or_provider_failed")

    params = urlencode({"oauth_success": "google_drive", "google_email": google_email})
    return RedirectResponse(url=f"{dashboard_url}?{params}")

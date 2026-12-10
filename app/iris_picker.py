"""Iris Drive Picker: dashboard config and short-lived, account-bound drive.file credentials.

Moved into the hub from slots/iris-limited/picker_app.py (12-09). Behaviour is unchanged: the browser only ever
receives an access token narrowed to drive.file, minted from the account's stored refresh token, and only for an
account on limited Drive access.
"""
import os

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .database import User, get_db
from .google_grants import find_google_token, refresh_token_value, verified_scopes
from .google_scopes import granted_scopes
from .limited_drive import BROWSER_SCOPES, DRIVE_FILE, can_migrate, is_limited, opt_in_allowed
from .oauth import validate_token
from .oauth_provider import MCPSubstratesOAuthProvider
from .registry import get_enabled_server_names, get_user_accounts

router = APIRouter()
_provider = MCPSubstratesOAuthProvider()


async def current_user(authorization: str = Header(""), db: Session = Depends(get_db)) -> User:
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value:
        raise HTTPException(401, "Sign in to MCPSubstrates")
    token = await _provider.load_access_token(value)
    user = db.get(User, int(token.subject)) if token and (token.subject or "").isdigit() else None
    user = user or validate_token(f"Bearer {value}", db)
    if user is None:
        raise HTTPException(401, "Sign in to MCPSubstrates")
    return user


@router.get("/servers/iris/picker/config")
def picker_config(user: User = Depends(current_user), db: Session = Depends(get_db)):
    enabled = "iris" in get_enabled_server_names(db, user)
    accounts = {}
    if enabled:
        for account in get_user_accounts(db, user, "iris"):
            scopes = verified_scopes(db, find_google_token(db, user.id, account))
            if is_limited(scopes):
                accounts[account] = "limited"
            elif opt_in_allowed(user) and can_migrate(scopes):
                accounts[account] = "can_migrate"
    return JSONResponse({"enabled": enabled and opt_in_allowed(user), "accounts": accounts},
                        headers={"Cache-Control": "no-store"})


class PickerRequest(BaseModel):
    account: str


@router.post("/servers/iris/picker/token")
async def picker_token(payload: PickerRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    grant = find_google_token(db, user.id, payload.account.strip())
    if "iris" not in get_enabled_server_names(db, user) or not is_limited(verified_scopes(db, grant)):
        raise HTTPException(403, "Choose a connected Google account with limited Drive access")

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token_value(grant),
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                "scope": DRIVE_FILE,
            })
        if response.status_code != 200:
            raise HTTPException(502, "Google could not refresh the limited Drive connection")
        reply = response.json()
    except (ValueError, httpx.RequestError):
        raise HTTPException(502, "Google could not refresh the limited Drive connection") from None

    scopes = granted_scopes(reply)
    if not reply.get("access_token") or DRIVE_FILE not in scopes or not scopes <= BROWSER_SCOPES:
        raise HTTPException(502, "Google did not return a limited Drive credential")

    return JSONResponse({
        "access_token": reply["access_token"],
        "developer_key": os.environ["IRIS_DRIVE_PICKER_KEY"],
        "app_id": os.environ["IRIS_DRIVE_PICKER_APP_ID"],
    }, headers={"Cache-Control": "no-store"})

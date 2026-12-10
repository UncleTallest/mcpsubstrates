"""Iris dashboard and short-lived, account-bound Drive Picker credentials."""
import os
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import User, get_db
from app.google_grants import find_google_token, refresh_token_value, verified_scopes
from app.google_scopes import granted_scopes
from app.limited_drive import BROWSER_SCOPES, DRIVE_FILE, can_migrate, is_limited, opt_in_allowed
from app.oauth import validate_token
from app.oauth_provider import MCPSubstratesOAuthProvider
from app.registry import get_enabled_server_names, get_user_accounts
from app.google_oauth import router as google_oauth_router

ASSETS = Path(__file__).parent
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
provider = MCPSubstratesOAuthProvider()
app.include_router(google_oauth_router)


@app.get("/dashboard")
def dashboard():
    return FileResponse(ASSETS / "dashboard.html", media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/assets/site.css")
def site_styles():
    return FileResponse(ASSETS / "site.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/assets/shell-theme.css")
def shell_styles():
    return FileResponse(ASSETS / "shell-theme.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/assets/iris-drive-picker.js")
def javascript():
    return FileResponse(ASSETS / "iris-drive-picker.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


async def current_user(authorization: str = Header(""), db: Session = Depends(get_db)):
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value:
        raise HTTPException(401, "Sign in to MCPSubstrates")
    token = await provider.load_access_token(value)
    user = db.get(User, int(token.subject)) if token and (token.subject or "").isdigit() else None
    user = user or validate_token(f"Bearer {value}", db)
    if user is None:
        raise HTTPException(401, "Sign in to MCPSubstrates")
    return user


@app.get("/servers/iris/picker/config")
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


@app.post("/servers/iris/picker/token")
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

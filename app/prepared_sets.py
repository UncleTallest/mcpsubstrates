"""Prepared Drive sets: make moving an Iris account to limited Drive access cheap.

Under drive.file, an account can only use files it created through Iris or picked in Google's Picker, and picking a
folder does not grant what is inside it. So before an account switches, we record every item under the folders it
works in (walked with a full-access account of the same hub user). After the switch, we ask Google which of those
the limited account can already open, and hand the rest to the Picker in batches of 100 (larger lists make the
embedded Picker URL too long: 100 IDs work, 400 fail, measured 2026-12-10).
"""
import asyncio
import json
import os
import re
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .database import PreparedDriveSet, User, get_db
from .google_grants import find_google_token, refresh_token_value, verified_scopes
from .google_scopes import AUTH
from .iris_picker import current_user
from .limited_drive import DRIVE_FILE, is_limited
from .registry import get_enabled_server_names, get_user_accounts

router = APIRouter()

DRIVE = AUTH + "drive"
FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
BATCH = 100
MAX_ITEMS = 5000
MAX_ROOTS = 20
CONCURRENCY = 8
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
URL_ID_RE = re.compile(r"/(?:folders|d)/([A-Za-z0-9_-]{10,128})|[?&]id=([A-Za-z0-9_-]{10,128})")


class SetError(Exception):
    """A problem worth showing the user as-is."""


def parse_roots(values: list[str]) -> list[str]:
    """Accept folder IDs or Drive links; return unique IDs in the order given."""
    roots: list[str] = []
    for raw in values:
        for piece in re.split(r"[\s,]+", raw or ""):
            if not piece:
                continue
            match = URL_ID_RE.search(piece)
            candidate = (match.group(1) or match.group(2)) if match else piece
            if not ID_RE.match(candidate):
                raise SetError(f"Not a Drive folder link or ID: {piece[:80]}")
            if candidate not in roots:
                roots.append(candidate)
    if not roots:
        raise SetError("Give at least one Drive folder link or ID.")
    if len(roots) > MAX_ROOTS:
        raise SetError(f"At most {MAX_ROOTS} folders per set.")
    return roots


async def mint_access_token(client: httpx.AsyncClient, grant, scope: str) -> str:
    """Exchange the account's stored refresh token for a short-lived access token narrowed to `scope`."""
    response = await client.post("https://oauth2.googleapis.com/token", data={
        "grant_type": "refresh_token",
        "refresh_token": refresh_token_value(grant),
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "scope": scope,
    })
    if response.status_code != 200 or not response.json().get("access_token"):
        raise SetError("Google could not refresh that account's connection. Reconnect it on the dashboard.")
    return response.json()["access_token"]


async def list_children(client: httpx.AsyncClient, token: str, folder_id: str) -> list[dict]:
    items, page = [], None
    while True:
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "fields": "nextPageToken,files(id,mimeType,shortcutDetails(targetId,targetMimeType))",
            "pageSize": 1000, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
        }
        if page:
            params["pageToken"] = page
        response = await client.get(DRIVE_API, params=params, headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 404:
            raise SetError(f"Folder {folder_id} was not found, or that account cannot see it.")
        if response.status_code != 200:
            raise SetError(f"Google refused to list folder {folder_id} ({response.status_code}).")
        data = response.json()
        items.extend(data.get("files", []))
        page = data.get("nextPageToken")
        if not page:
            return items


async def walk(client: httpx.AsyncClient, token: str, roots: list[str]) -> list[str]:
    """Every item under the roots (roots included), following folder shortcuts once. Order: breadth-first."""
    found: list[str] = []
    seen: set[str] = set()
    level = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            found.append(root)
            level.append(root)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def children(folder_id):
        async with gate:
            return await list_children(client, token, folder_id)

    while level:
        results = await asyncio.gather(*(children(folder) for folder in level))
        level = []
        for entries in results:
            for item in entries:
                item_id = item["id"]
                if item_id in seen:
                    continue          # already listed (or queued): never walk a folder twice
                seen.add(item_id)
                found.append(item_id)
                if item.get("mimeType") == FOLDER:
                    level.append(item_id)
                target = item.get("shortcutDetails") or {}
                if target.get("targetId") and target.get("targetId") not in seen:
                    seen.add(target["targetId"])
                    found.append(target["targetId"])
                    if target.get("targetMimeType") == FOLDER:
                        level.append(target["targetId"])
            if len(found) > MAX_ITEMS:
                raise SetError(f"Those folders hold more than {MAX_ITEMS} items. Choose narrower folders.")
    return found


async def unreadable(client: httpx.AsyncClient, token: str, ids: list[str]) -> list[str]:
    """The IDs this (limited) token cannot open, in the order given."""
    gate = asyncio.Semaphore(CONCURRENCY)

    async def readable(item_id):
        async with gate:
            response = await client.get(f"{DRIVE_API}/{item_id}", params={"fields": "id", "supportsAllDrives": "true"},
                                        headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 200:
            return True
        if response.status_code in (403, 404):
            return False
        raise SetError(f"Google returned {response.status_code} while checking access; try again shortly.")

    flags = await asyncio.gather(*(readable(item_id) for item_id in ids))
    return [item_id for item_id, ok in zip(ids, flags) if not ok]


# ---------------------------------------------------------------------------- helpers over the database

def _own_account(db: Session, user: User, account: str) -> str:
    wanted = (account or "").strip().casefold()
    for label in get_user_accounts(db, user, "iris"):
        if label.casefold() == wanted:
            return label
    raise HTTPException(404, "That Google account is not connected to your Iris.")


def _require_iris(db: Session, user: User) -> None:
    if "iris" not in get_enabled_server_names(db, user):
        raise HTTPException(403, "Iris is not enabled for your account.")


def _set_for(db: Session, user: User, account: str) -> PreparedDriveSet | None:
    return db.query(PreparedDriveSet).filter_by(user_id=user.id, account=account.casefold()).one_or_none()


def summary(row: PreparedDriveSet | None) -> dict | None:
    if row is None:
        return None
    items = json.loads(row.item_ids)
    pending = None if row.pending_ids is None else json.loads(row.pending_ids)
    return {
        "roots": json.loads(row.roots), "source_account": row.source_account, "total": len(items),
        "pending": None if pending is None else len(pending),
        "batches": None if pending is None else -(-len(pending) // BATCH),
        "built_at": row.built_at.isoformat() + "Z",
        "checked_at": row.checked_at.isoformat() + "Z" if row.checked_at else None,
    }


def _limited_grant(db: Session, user: User, account: str):
    grant = find_google_token(db, user.id, account)
    if not is_limited(verified_scopes(db, grant)):
        raise HTTPException(409, "This account still has full Drive access, so it can already open everything. "
                                 "Check again after it switches to limited Drive access.")
    return grant


def _no_store(payload) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------- routes

@router.get("/servers/iris/picker/sets")
def list_sets(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_iris(db, user)
    rows = db.query(PreparedDriveSet).filter_by(user_id=user.id).all()
    return _no_store({"sets": {row.account: summary(row) for row in rows}, "batch_size": BATCH})


class BuildRequest(BaseModel):
    account: str
    source_account: str
    folders: list[str]


@router.post("/servers/iris/picker/sets")
async def build_set(payload: BuildRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_iris(db, user)
    account = _own_account(db, user, payload.account)
    source = _own_account(db, user, payload.source_account)
    source_grant = find_google_token(db, user.id, source)
    if DRIVE not in verified_scopes(db, source_grant):
        raise HTTPException(400, f"{source} has limited Drive access, so it cannot see whole folders. "
                                 "Choose an account that still has full Drive access.")
    try:
        roots = parse_roots(payload.folders)
        async with httpx.AsyncClient(timeout=30) as client:
            token = await mint_access_token(client, source_grant, DRIVE)
            items = await walk(client, token, roots)
    except SetError as error:
        raise HTTPException(400, str(error)) from None
    except httpx.RequestError:
        raise HTTPException(502, "Google could not be reached; try again shortly.") from None

    row = _set_for(db, user, account) or PreparedDriveSet(user_id=user.id, account=account.casefold())
    # Keep anything still waiting from before (new files queued from the login's other accounts live here too).
    carried = json.loads(row.pending_ids) if row.pending_ids else []
    items = list(dict.fromkeys(items + carried))
    row.source_account, row.roots, row.item_ids = source, json.dumps(roots), json.dumps(items)
    row.pending_ids, row.checked_at, row.built_at = None, None, datetime.utcnow()
    db.add(row)
    db.commit()
    return _no_store({"account": account, "set": summary(row)})


class AccountRequest(BaseModel):
    account: str


@router.post("/servers/iris/picker/sets/check")
async def check_set(payload: AccountRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Ask Google which prepared items the limited account still cannot open."""
    _require_iris(db, user)
    account = _own_account(db, user, payload.account)
    row = _set_for(db, user, account)
    if row is None:
        raise HTTPException(404, "No prepared files for this account yet.")
    grant = _limited_grant(db, user, account)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            token = await mint_access_token(client, grant, DRIVE_FILE)
            pending = await unreadable(client, token, json.loads(row.item_ids))
    except SetError as error:
        raise HTTPException(502, str(error)) from None
    except httpx.RequestError:
        raise HTTPException(502, "Google could not be reached; try again shortly.") from None
    row.pending_ids, row.checked_at = json.dumps(pending), datetime.utcnow()
    db.commit()
    return _no_store({"account": account, "set": summary(row)})


@router.get("/servers/iris/picker/sets/batch")
def next_batch(account: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The next (up to) 100 items for the Picker."""
    _require_iris(db, user)
    account = _own_account(db, user, account)
    row = _set_for(db, user, account)
    if row is None or row.pending_ids is None:
        raise HTTPException(409, "Check the prepared files first.")
    _limited_grant(db, user, account)
    pending = json.loads(row.pending_ids)
    return _no_store({"account": account, "ids": pending[:BATCH], "remaining": len(pending),
                      "batches": -(-len(pending) // BATCH)})


class PickedRequest(BaseModel):
    account: str
    ids: list[str]


@router.post("/servers/iris/picker/sets/picked")
async def picked(payload: PickedRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """After a Picker pass: re-check just the IDs offered in that batch, and drop the ones now granted."""
    _require_iris(db, user)
    account = _own_account(db, user, payload.account)
    row = _set_for(db, user, account)
    if row is None or row.pending_ids is None:
        raise HTTPException(409, "Check the prepared files first.")
    grant = _limited_grant(db, user, account)
    pending = json.loads(row.pending_ids)
    offered = [item_id for item_id in dict.fromkeys(payload.ids) if item_id in set(pending)][:BATCH]
    if offered:
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                token = await mint_access_token(client, grant, DRIVE_FILE)
                still = set(await unreadable(client, token, offered))
        except SetError as error:
            raise HTTPException(502, str(error)) from None
        except httpx.RequestError:
            raise HTTPException(502, "Google could not be reached; try again shortly.") from None
        granted = set(offered) - still
        row.pending_ids = json.dumps([item_id for item_id in pending if item_id not in granted])
        row.checked_at = datetime.utcnow()
        db.commit()
    return _no_store({"account": account, "set": summary(row)})


@router.post("/servers/iris/picker/sets/dismiss")
def dismiss(payload: AccountRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Stop offering what is still waiting (files that never show up in the picker), keeping the list itself."""
    _require_iris(db, user)
    account = _own_account(db, user, payload.account)
    row = _set_for(db, user, account)
    if row is None:
        raise HTTPException(404, "No prepared files for this account yet.")
    waiting = set(json.loads(row.pending_ids or "[]"))
    row.item_ids = json.dumps([item_id for item_id in json.loads(row.item_ids) if item_id not in waiting])
    row.pending_ids, row.checked_at = "[]", datetime.utcnow()
    db.commit()
    return _no_store({"account": account, "set": summary(row)})


@router.delete("/servers/iris/picker/sets")
def delete_set(account: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_iris(db, user)
    account = _own_account(db, user, account)
    row = _set_for(db, user, account)
    if row is not None:
        db.delete(row)
        db.commit()
    return _no_store({"account": account, "deleted": row is not None})

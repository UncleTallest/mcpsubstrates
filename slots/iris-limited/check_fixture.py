"""Report which fixture items one limited Iris account can open (read-only).

Env: CHECK_ACCOUNT (Google account), FIXTURE_IDS (comma list of Drive IDs). Runs inside the opt-in container.
Prints one line per ID: 200 means Iris can open it with this account's drive.file grant.
"""
import asyncio
import json
import os

import httpx

from app.database import SessionLocal, User
from app.google_grants import find_google_token, refresh_token_value, verified_scopes
from app.limited_drive import is_limited

ACCOUNT = os.environ["CHECK_ACCOUNT"]
IDS = [i for i in os.environ["FIXTURE_IDS"].split(",") if i]


async def check():
    with SessionLocal() as db:
        grants = [find_google_token(db, user.id, ACCOUNT) for user in db.query(User).filter_by(is_admin=True)]
        grants = [g for g in grants if g is not None]
        assert len(grants) == 1, "account missing or ambiguous"
        grant = grants[0]
        assert is_limited(verified_scopes(db, grant)), "account is not on limited Drive access"
        refresh = refresh_token_value(grant)
    async with httpx.AsyncClient(timeout=20) as client:
        token = (await client.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "refresh_token", "refresh_token": refresh,
            "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        })).json()["access_token"]
        rows = []
        for file_id in IDS:
            r = await client.get(f"https://www.googleapis.com/drive/v3/files/{file_id}",
                                 params={"fields": "name,mimeType", "supportsAllDrives": "true"},
                                 headers={"Authorization": "Bearer " + token})
            rows.append({"id": file_id, "status": r.status_code, "name": r.json().get("name") if r.status_code == 200 else None})
    print(json.dumps({"account": ACCOUNT, "visible": sum(r["status"] == 200 for r in rows), "of": len(rows), "items": rows}, indent=1))


asyncio.run(check())

"""Check the migrated admin credential, its optional grants, and its Picker token."""
import asyncio
import json
import os

import httpx

from app.database import SessionLocal, User
from app.google_grants import find_google_token, refresh_token_value, verified_scopes
from app.google_scopes import FEATURE_SCOPES, granted_scopes
from app.limited_drive import ALLOWED_OFFLINE_SCOPES, NARROW_SCOPES
from app.iris_picker import PickerRequest, picker_token

ACCOUNT = os.environ["CHECK_ACCOUNT"]
FEATURES = set(filter(None, os.environ.get("CHECK_FEATURES", "").split(",")))
EXPECTED = NARROW_SCOPES | frozenset().union(*(FEATURE_SCOPES[name] for name in FEATURES))


async def check():
    with SessionLocal() as db:
        admins = [(user, find_google_token(db, user.id, ACCOUNT)) for user in db.query(User).filter_by(is_admin=True)]
        matches = [(user, grant) for user, grant in admins if grant is not None]
        assert len(matches) == 1
        user, grant = matches[0]
        stored = verified_scopes(db, grant)
        if not EXPECTED <= stored <= ALLOWED_OFFLINE_SCOPES:
            print(json.dumps({"migration_verified": False, "stored_scopes": sorted(stored)}))
            return
        async with httpx.AsyncClient(timeout=17) as client:
            refreshed = await client.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token_value(grant),
                "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            })
            assert refreshed.status_code == 200
            bundle = refreshed.json()
            scopes = granted_scopes(bundle)
            assert EXPECTED <= scopes <= ALLOWED_OFFLINE_SCOPES
            calendar = await client.get("https://www.googleapis.com/calendar/v3/users/me/calendarList", params={"maxResults": 1},
                                        headers={"Authorization": "Bearer " + bundle["access_token"]})
            assert calendar.status_code == 200
        token_response = await picker_token(PickerRequest(account=ACCOUNT), user, db)
        assert token_response.status_code == 200
        print(json.dumps({"migration_verified": True, "saved_grants": sorted(FEATURES),
                          "broad_drive_and_sheets_absent": True, "calendar_read_http": calendar.status_code, "limited_picker_token_issued": True}))


asyncio.run(check())

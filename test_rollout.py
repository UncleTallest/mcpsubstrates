import hashlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import HTTPException

from app import google_oauth as oauth
from app.google_scopes import EMAIL as EMAIL_SCOPE, FEATURE_SCOPES
from app.limited_drive import ALLOWED_OFFLINE_SCOPES, BROAD_SCOPES, CONNECT, MIGRATE, NARROW_SCOPES, can_migrate, is_limited, limited_scopes

FEATURES = FEATURE_SCOPES["calendar_read"] | FEATURE_SCOPES["photos_picker"]
BROAD_GRANT = {EMAIL_SCOPE} | BROAD_SCOPES | FEATURES
EMAIL = "operator@example.invalid"
ACCOUNT = "google@example.invalid"
USER = SimpleNamespace(id=7, email=EMAIL, is_admin=True)
LINK = SimpleNamespace(account_label=ACCOUNT, env_value="encrypted-token-fixture")
REQUEST = SimpleNamespace(headers={}, url=SimpleNamespace(scheme="https", netloc="example.invalid"), query_params={})


def grant_response(scopes, refresh=None):
    result = {"access_token": "access-fixture", "scope": " ".join(sorted(scopes))}
    if refresh:
        result["refresh_token"] = refresh
    return httpx.Response(200, json=result)


class Consent(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "fixture", "GOOGLE_CLIENT_SECRET": "fixture",
                                "IRIS_LIMITED_OPT_IN_ADMIN_ONLY": "1"}).start()
        patch.object(oauth, "_resolve_user_from_token", return_value=USER).start()
        patch.object(oauth, "get_enabled_server_names", return_value=["iris"]).start()
        self.store = patch.object(oauth, "store_feature_state", return_value="iris2-fixture").start()
        self.save = patch.object(oauth, "save_verified_grant").start()

    def prepare(self, mode, account, scopes, linked):
        with patch.object(oauth, "find_google_token", return_value=linked), patch.object(oauth, "verified_scopes", return_value=scopes):
            reply = oauth.prepare_google_consent(REQUEST, "test", MagicMock(), mode, account)
        return parse_qs(urlsplit(reply.headers["location"]).query)

    def test_migration_requests_all_previously_granted_optional_scopes(self):
        params = self.prepare(MIGRATE, ACCOUNT, BROAD_GRANT, LINK)
        self.assertEqual(set(params["scope"][0].split()), NARROW_SCOPES | FEATURES)
        self.assertEqual(params["include_granted_scopes"], ["false"])
        self.assertEqual(params["prompt"], ["consent"])
        self.assertEqual(params["login_hint"], [ACCOUNT])
        marker = self.store.call_args.args[2]
        self.assertEqual(marker, MIGRATE + ":" + hashlib.sha256(LINK.env_value.encode()).hexdigest())

    def test_fresh_limited_and_existing_broad_links_are_distinct(self):
        narrow = self.prepare(CONNECT, "", frozenset(), None)
        broad = self.prepare(None, None, frozenset(), None)
        self.assertEqual(set(narrow["scope"][0].split()), NARROW_SCOPES)
        self.assertTrue(BROAD_SCOPES <= set(broad["scope"][0].split()))
        self.assertEqual(broad["include_granted_scopes"], ["true"])

    def test_existing_limited_link_gets_an_explicit_feature_request(self):
        params = self.prepare("calendar_owned_write", ACCOUNT, NARROW_SCOPES | FEATURES, LINK)
        self.assertEqual(params["include_granted_scopes"], ["false"])
        self.assertEqual(set(params["scope"][0].split()), NARROW_SCOPES | FEATURES | FEATURE_SCOPES["calendar_owned_write"])

    def test_non_admin_cannot_initiate_opt_in_during_rehearsal(self):
        with patch.object(oauth, "_resolve_user_from_token", return_value=SimpleNamespace(is_admin=False)):
            with self.assertRaises(HTTPException) as context:
                self.prepare(CONNECT, "", frozenset(), None)
        self.assertEqual(context.exception.status_code, 403)

    def test_tester_base_connect_is_limited_but_broad_users_keep_full_drive(self):
        tester = SimpleNamespace(id=8, email="tester@example.invalid", is_admin=False)
        family = SimpleNamespace(id=9, email="family@example.invalid", is_admin=False)
        with patch.dict(os.environ, {"IRIS_BROAD_DRIVE_USERS": "Family@example.invalid"}):
            with patch.object(oauth, "_resolve_user_from_token", return_value=tester):
                narrow = self.prepare(None, None, frozenset(), None)
            with patch.object(oauth, "_resolve_user_from_token", return_value=family):
                broad = self.prepare(None, None, frozenset(), None)
        self.assertEqual(set(narrow["scope"][0].split()), NARROW_SCOPES)
        self.assertEqual(self.store.call_args_list[-2].args[2], CONNECT)
        self.assertTrue(BROAD_SCOPES <= set(broad["scope"][0].split()))

    async def callback(self, exchange, refreshed, pinned=None):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = USER
        pin = pinned or hashlib.sha256(LINK.env_value.encode()).hexdigest()
        pending = {"user_id": USER.id, "account": ACCOUNT, "feature": f"{MIGRATE}:{pin}"}
        google = SimpleNamespace(
            post=AsyncMock(side_effect=[exchange, refreshed]),
            get=AsyncMock(return_value=httpx.Response(200, json={"email": ACCOUNT, "verified_email": True})),
        )
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=google)
        context.__aexit__ = AsyncMock(return_value=None)
        with patch.object(oauth, "consume_feature_state", return_value=pending), \
             patch.object(oauth, "find_google_token", return_value=LINK), \
             patch.object(oauth, "verified_scopes", return_value=BROAD_GRANT), \
             patch.object(oauth.httpx, "AsyncClient", return_value=context):
            reply = await oauth.google_oauth_callback(REQUEST, "code-fixture", "iris2-fixture", None, db)
        return reply.headers["location"]

    async def test_success_stores_verified_replacement(self):
        expected = NARROW_SCOPES | FEATURES
        result = await self.callback(grant_response(expected, "replacement-fixture"), grant_response(expected))
        self.assertIn("oauth_success", result)
        self.assertEqual((LINK, LINK.env_value, "replacement-fixture", expected), self.save.call_args.args[3:])

    async def test_replacement_is_not_stored_without_optional_scopes(self):
        expected = NARROW_SCOPES | FEATURES
        result = await self.callback(grant_response(expected, "replacement-fixture"), grant_response(NARROW_SCOPES))
        self.assertIn("offline_scope_not_granted", result)
        self.save.assert_not_called()

    async def test_replacement_is_not_stored_if_broad_scope_returns(self):
        expected = NARROW_SCOPES | FEATURES
        result = await self.callback(grant_response(expected, "replacement-fixture"), grant_response(expected | BROAD_SCOPES))
        self.assertIn("offline_scope_not_granted", result)
        self.save.assert_not_called()

    async def test_no_refresh_token_or_changed_account_preserves_existing_connection(self):
        expected = NARROW_SCOPES | FEATURES
        result = await self.callback(grant_response(expected), None)
        self.assertIn("no_refresh_token", result)
        result = await self.callback(grant_response(expected, "replacement-fixture"), None, "changed")
        self.assertIn("account_changed", result)
        self.save.assert_not_called()

    def test_picker_eligibility_accepts_optional_grants(self):
        self.assertTrue(is_limited(NARROW_SCOPES | FEATURES))
        self.assertFalse(is_limited(NARROW_SCOPES | BROAD_SCOPES))
        self.assertTrue(can_migrate(BROAD_GRANT))
        self.assertTrue(limited_scopes(BROAD_GRANT) <= ALLOWED_OFFLINE_SCOPES)


if __name__ == "__main__":
    unittest.main()

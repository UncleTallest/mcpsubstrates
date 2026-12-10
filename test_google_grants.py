import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base, MCPServer, User, encrypt_token
from app.google_grants import consume_feature_state, find_google_token, refresh_token_value, save_verified_grant, verified_scopes
from app.google_scopes import BASE_SCOPES, EMAIL, FEATURE_SCOPES, granted_scopes, request_scopes, required_offline_scopes


class IncrementalConsentTests(unittest.TestCase):
    def test_new_feature_request_does_not_repeat_drive_or_sheets(self):
        for feature, additions in FEATURE_SCOPES.items():
            self.assertEqual(request_scopes(feature), additions | {EMAIL})
            self.assertEqual(required_offline_scopes(feature, BASE_SCOPES), additions | BASE_SCOPES)
        self.assertEqual(granted_scopes({"scope": "a b a"}), {"a", "b"})
        self.assertEqual(granted_scopes({}), set())

    @patch.dict("os.environ", {"TOKEN_ENCRYPTION_KEY": "a7" * 32})
    def test_scope_metadata_is_bound_to_one_current_account_token(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(email="hub@example.test")
            db.add_all([
                user, MCPServer(name="iris", display_name="Iris", tools_prefix="iris_", endpoint="", token_policy="user_provided"),
            ])
            db.commit()
            save_verified_grant(db, user.id, "one@example.test", None, None, "refresh-one", BASE_SCOPES)
            save_verified_grant(db, user.id, "two@example.test", None, None, "refresh-two", BASE_SCOPES)
            one = find_google_token(db, user.id, "ONE@example.test")
            two = find_google_token(db, user.id, "two@example.test")
            stored = one.env_value
            expanded = BASE_SCOPES | FEATURE_SCOPES["calendar_read"]
            save_verified_grant(db, user.id, one.account_label, one, stored, None, expanded)
            self.assertEqual(one.env_value, stored)
            self.assertEqual(refresh_token_value(one), "refresh-one")
            self.assertEqual(verified_scopes(db, one), expanded)
            self.assertEqual(verified_scopes(db, two), BASE_SCOPES)

            one.env_value = encrypt_token("reconnect-through-old-color")
            db.commit()
            self.assertEqual(verified_scopes(db, one), set())
            with self.assertRaises(ValueError):
                save_verified_grant(db, user.id, one.account_label, one, stored, "stale", expanded)
            db.rollback()
            self.assertEqual(refresh_token_value(one), "reconnect-through-old-color")


class CallbackTests(unittest.IsolatedAsyncioTestCase):
    @patch.dict("os.environ", {"TOKEN_ENCRYPTION_KEY": "bc" * 32})
    async def test_existing_token_can_be_reused_only_when_google_verifies_new_offline_scope(self):
        import time
        from unittest.mock import AsyncMock, MagicMock
        import httpx
        from starlette.requests import Request
        from app.google_oauth import _pending_auths, google_oauth_callback

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        req = Request({"type": "http", "scheme": "https", "headers": [(b"host", b"hub.example.test")],
                       "path": "/servers/iris/oauth/callback", "query_string": b""})
        additional = FEATURE_SCOPES["calendar_read"]
        combined = " ".join(sorted(BASE_SCOPES | additional))
        access = {"access_token": "fake-one-time-access", "scope": combined}
        stored = {"access_token": "fake-offline-access", "scope": combined}
        with Session(engine) as db:
            user = User(email="hub@example.test")
            db.add_all([
                user, MCPServer(name="iris", display_name="Iris", tools_prefix="iris_", endpoint="", token_policy="user_provided"),
            ])
            db.commit()
            save_verified_grant(db, user.id, "selected@example.test", None, None, "test-refresh", BASE_SCOPES)
            token = find_google_token(db, user.id, "selected@example.test")
            encrypted = token.env_value
            for identity, offline, expected in (
                ("wrong@example.test", stored, "wrong_google_account"),
                ("selected@example.test", {"scope": " ".join(BASE_SCOPES)}, "offline_scope_not_granted"),
                ("selected@example.test", stored, "oauth_success"),
            ):
                _pending_auths["test-state"] = {
                    "user_id": user.id, "created_at": time.time(),
                    "account": "selected@example.test", "feature": "calendar_read",
                }
                client = MagicMock()
                client.__aenter__ = AsyncMock(return_value=client)
                client.__aexit__ = AsyncMock()
                client.post = AsyncMock(side_effect=[httpx.Response(200, json=access), httpx.Response(200, json=offline)])
                client.get = AsyncMock(return_value=httpx.Response(200, json={"email": identity, "verified_email": True}))
                with patch("app.google_oauth.httpx.AsyncClient", return_value=client):
                    response = await google_oauth_callback(req, code="test-code", state="test-state", error=None, db=db)
                self.assertIn(expected, response.headers["location"])
                self.assertEqual(token.env_value, encrypted)
                self.assertEqual(verified_scopes(db, token), BASE_SCOPES | (additional if expected == "oauth_success" else set()))

    @patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "test-client", "TOKEN_ENCRYPTION_KEY": "a7" * 32})
    async def test_feature_route_targets_one_existing_account_and_requests_only_feature_scopes(self):
        from urllib.parse import parse_qs, urlsplit
        from starlette.requests import Request
        from app.google_oauth import GoogleConsentRequest, _pending_auths, start_google_feature

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        req = Request({"type": "http", "scheme": "https", "headers": [(b"host", b"hub.example.test")],
                       "path": "/servers/iris/oauth/start", "query_string": b""})
        with Session(engine) as db:
            user = User(email="hub@example.test")
            db.add_all([
                user, MCPServer(name="iris", display_name="Iris", tools_prefix="iris_", endpoint="", token_policy="user_provided"),
            ])
            db.commit()
            save_verified_grant(db, user.id, "selected@example.test", None, None, "test-refresh", BASE_SCOPES)
            with patch("app.google_oauth._resolve_user_from_token", return_value=user):
                result = await start_google_feature(
                    req, GoogleConsentRequest(feature="photos_picker", account="SELECTED@example.test"),
                    authorization="Bearer temporary", db=db,
                )
            query = parse_qs(urlsplit(result["authorization_url"]).query)
            self.assertEqual(query["include_granted_scopes"], ["true"])
            self.assertEqual(query["login_hint"], ["selected@example.test"])
            self.assertEqual(set(query["scope"][0].split()), FEATURE_SCOPES["photos_picker"] | {EMAIL})
            state = query["state"][0]
            with Session(engine) as other_process:
                self.assertEqual(consume_feature_state(other_process, state)["account"], "selected@example.test")
                self.assertIsNone(consume_feature_state(other_process, state))

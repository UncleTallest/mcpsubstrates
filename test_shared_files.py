"""New shared files: a create on one account is queued for the login's other limited accounts."""
import os
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("GOOGLE_CLIENT_ID", "x")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from app.database import SessionLocal, PreparedDriveSet, init_db
init_db()
from app import prepared_sets as ps
from app import shared_files as sf
from app.limited_drive import BROWSER_SCOPES
from app.main import app

USER = SimpleNamespace(id=4343, email="household@example.test", is_admin=False)
POE, ROOK, VIRGIL, FULL = ("poe@example.test", "rook@example.test", "virgil@example.test", "full@example.test")
ACCOUNTS = [POE, ROOK, VIRGIL, FULL]
LIM = frozenset(BROWSER_SCOPES)
SCOPES = {POE: LIM, ROOK: LIM, VIRGIL: LIM, FULL: frozenset({ps.DRIVE})}
NEW_ID = "1NewFileId_abcdefgh"


def result(payload):
    return {"content": [{"type": "text", "text": json.dumps(payload)}]}


class CreatedItem(unittest.TestCase):
    def test_each_creator(self):
        self.assertEqual(sf.created_item("iris_drive_write", result({"success": True, "fileId": NEW_ID, "created": True})), NEW_ID)
        self.assertIsNone(sf.created_item("iris_drive_write", result({"success": True, "fileId": NEW_ID, "created": False})))
        self.assertEqual(sf.created_item("iris_drive_create_folder", result({"folderId": NEW_ID, "created": ["a"]})), NEW_ID)
        self.assertIsNone(sf.created_item("iris_drive_create_folder", result({"folderId": NEW_ID, "created": [], "existed": ["a"]})))
        self.assertEqual(sf.created_item("iris_docs_create", result({"documentId": NEW_ID})), NEW_ID)
        self.assertEqual(sf.created_item("iris_sheets_create", result({"spreadsheetId": NEW_ID})), NEW_ID)

    def test_ignores_other_tools_errors_and_junk(self):
        self.assertIsNone(sf.created_item("iris_drive_read", result({"fileId": NEW_ID, "created": True})))
        self.assertIsNone(sf.created_item("iris_docs_create", {"error": "boom"}))
        self.assertIsNone(sf.created_item("iris_docs_create", {"content": [{"type": "text", "text": "not json"}]}))
        self.assertIsNone(sf.created_item("iris_docs_create", result({"documentId": "../../etc"})))


def note(*args):
    asyncio.run(sf.note_created(*args))


SHARED_ALL = [{"type": "user", "emailAddress": a} for a in ACCOUNTS]


class SharedWith(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(sf.shared_with([{"type": "user", "emailAddress": "ROOK@example.test"}], ROOK))
        self.assertFalse(sf.shared_with([{"type": "user", "emailAddress": POE}], ROOK))
        self.assertTrue(sf.shared_with([{"type": "anyone"}], ROOK))
        self.assertTrue(sf.shared_with([{"type": "domain", "domain": "example.test"}], ROOK))
        self.assertFalse(sf.shared_with([{"type": "domain", "domain": "other.test"}], ROOK))
        self.assertFalse(sf.shared_with([{"type": "group", "emailAddress": "fam@example.test"}], ROOK))


class Queueing(unittest.TestCase):
    def setUp(self):
        grants = {a: SimpleNamespace(label=a) for a in ACCOUNTS}
        for target, name, kw in [
            (sf, "get_user_accounts", dict(return_value=ACCOUNTS)),
            (sf, "find_google_token", dict(side_effect=lambda db, uid, acc: grants.get(acc))),
            (sf, "verified_scopes", dict(side_effect=lambda db, g: SCOPES[g.label] if g else frozenset())),
            (sf, "item_permissions", dict(new_callable=AsyncMock, return_value=SHARED_ALL)),
        ]:
            p = patch.object(target, name, **kw)
            started = p.start()
            self.addCleanup(p.stop)
            if name == "item_permissions":
                self.perms = started
        self.db = SessionLocal()
        self.addCleanup(self.db.close)
        self.db.query(PreparedDriveSet).filter_by(user_id=USER.id).delete()
        self.db.commit()

    def rows(self):
        self.db.expire_all()
        return {r.account: r for r in self.db.query(PreparedDriveSet).filter_by(user_id=USER.id)}

    def test_queues_for_other_limited_accounts_only(self):
        note(self.db, USER, "iris_docs_create", {"account": "poe@", "title": "x"}, result({"documentId": NEW_ID}))
        rows = self.rows()
        self.assertEqual(set(rows), {ROOK, VIRGIL})         # not the creator, not the full-Drive account
        for row in rows.values():
            self.assertEqual((json.loads(row.item_ids), json.loads(row.pending_ids), json.loads(row.roots)),
                             ([NEW_ID], [NEW_ID], []))
            self.assertEqual(row.source_account, POE)
            self.assertEqual(ps.summary(row)["pending"], 1)
        # Same item again does not duplicate.
        note(self.db, USER, "iris_docs_create", {"account": POE.upper()}, result({"documentId": NEW_ID}))
        self.assertEqual(json.loads(self.rows()[ROOK].pending_ids), [NEW_ID])

    def test_appends_to_existing_set_and_leaves_unchecked_sets_unchecked(self):
        self.db.add(PreparedDriveSet(user_id=USER.id, account=ROOK, source_account=FULL, roots='["r"]',
                                     item_ids='["old1"]', pending_ids=None))
        self.db.commit()
        note(self.db, USER, "iris_sheets_create", {"account": VIRGIL}, result({"spreadsheetId": NEW_ID}))
        rook = self.rows()[ROOK]
        self.assertEqual((json.loads(rook.item_ids), rook.pending_ids, rook.source_account), (["old1", NEW_ID], None, FULL))

    def test_unknown_or_ambiguous_account_does_nothing(self):
        note(self.db, USER, "iris_docs_create", {"account": "nobody@"}, result({"documentId": NEW_ID}))
        note(self.db, USER, "iris_docs_create", {}, result({"documentId": NEW_ID}))
        self.assertEqual(self.rows(), {})

    def test_only_accounts_it_is_shared_with(self):
        self.perms.return_value = [{"type": "user", "emailAddress": POE}, {"type": "user", "emailAddress": VIRGIL}]
        note(self.db, USER, "iris_docs_create", {"account": POE}, result({"documentId": NEW_ID}))
        self.assertEqual(set(self.rows()), {VIRGIL})

    def test_unreadable_permissions_fall_back_to_everyone(self):
        self.perms.return_value = None
        note(self.db, USER, "iris_docs_create", {"account": POE}, result({"documentId": NEW_ID}))
        self.assertEqual(set(self.rows()), {ROOK, VIRGIL})

    def test_never_raises(self):
        with patch.object(sf, "queue_for", side_effect=RuntimeError("db down")):
            note(self.db, USER, "iris_docs_create", {"account": POE}, result({"documentId": NEW_ID}))


RealClient = httpx.AsyncClient


class ItemPermissions(unittest.TestCase):
    def run_with(self, handler, scopes):
        minted = []
        async def mint(client, grant, scope):
            minted.append(scope)
            return "tok"
        with patch.object(sf, "find_google_token", return_value=SimpleNamespace(label=POE)), \
             patch.object(sf, "verified_scopes", return_value=scopes), \
             patch.object(sf, "mint_access_token", side_effect=mint), \
             patch.object(sf.httpx, "AsyncClient", side_effect=lambda **kw: RealClient(transport=httpx.MockTransport(handler))):
            return asyncio.run(sf.item_permissions(None, USER, POE, NEW_ID)), minted

    def test_reads_with_creator_access(self):
        perms = [{"type": "user", "emailAddress": ROOK}]
        def handler(request):
            assert request.headers["Authorization"] == "Bearer tok" and request.url.path.endswith(NEW_ID)
            return httpx.Response(200, json={"permissions": perms})
        self.assertEqual(self.run_with(handler, LIM), (perms, [sf.DRIVE_FILE]))
        self.assertEqual(self.run_with(handler, frozenset({ps.DRIVE}))[1], [ps.DRIVE])

    def test_unreadable_is_none(self):
        self.assertIsNone(self.run_with(lambda r: httpx.Response(403), LIM)[0])
        self.assertIsNone(self.run_with(lambda r: httpx.Response(200, json={"id": NEW_ID}), LIM)[0])
        def boom(request):
            raise httpx.ConnectError("down")
        self.assertIsNone(self.run_with(boom, LIM)[0])


class DismissRoute(unittest.TestCase):
    def test_dismiss_clears_waiting_and_rebuild_carries_waiting(self):
        app.dependency_overrides[ps.current_user] = lambda: USER
        self.addCleanup(app.dependency_overrides.clear)
        for name, kw in [("get_enabled_server_names", dict(return_value=["iris"])),
                         ("get_user_accounts", dict(return_value=ACCOUNTS))]:
            p = patch.object(ps, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        db = SessionLocal()
        self.addCleanup(db.close)
        db.query(PreparedDriveSet).filter_by(user_id=USER.id).delete()
        db.add(PreparedDriveSet(user_id=USER.id, account=ROOK, source_account=POE, roots="[]",
                                item_ids='["done1", "wait1"]', pending_ids='["wait1"]'))
        db.commit()
        c = TestClient(app)

        # Rebuild from folders keeps what was still waiting.
        grants = {a: SimpleNamespace(label=a) for a in ACCOUNTS}
        with patch.object(ps, "find_google_token", side_effect=lambda d, u, a: grants.get(a)), \
             patch.object(ps, "verified_scopes", side_effect=lambda d, g: SCOPES[g.label]), \
             patch.object(ps, "mint_access_token", return_value="t"), \
             patch.object(ps, "walk", return_value=["walked1"]):
            s = c.post("/servers/iris/picker/sets", json={"account": ROOK, "source_account": FULL,
                                                          "folders": ["1Yw_yKwg0fqB6CbmB6uRDEO-H0EqGsYFH"]}).json()["set"]
        self.assertEqual(s["total"], 2)          # walked1 + wait1

        db.query(PreparedDriveSet).filter_by(user_id=USER.id, account=ROOK).update({"pending_ids": '["wait1"]'})
        db.commit()
        r = c.post("/servers/iris/picker/sets/dismiss", json={"account": ROOK})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["set"]["pending"], r.json()["set"]["total"]), (0, 1))
        self.assertEqual(c.post("/servers/iris/picker/sets/dismiss", json={"account": VIRGIL}).status_code, 404)


if __name__ == "__main__":
    unittest.main()

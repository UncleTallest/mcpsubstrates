"""Prepared Drive sets: folder walk, already-granted filter, batches of 100, and the route flow."""
import os
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("GOOGLE_CLIENT_ID", "x")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from app.database import init_db
init_db()
from app import prepared_sets as ps
from app.limited_drive import BROWSER_SCOPES
from app.main import app

FOLDER, SHORTCUT, DOC = ps.FOLDER, ps.SHORTCUT, "application/vnd.google-apps.document"
RealClient = httpx.AsyncClient


def fid(name):            # Drive-looking IDs for readable tests
    return (name + "_" * 12)[:12]


# A small Drive: root -> a (folder) -> a1, a2; root -> b (doc); root -> s (shortcut to folder x) ; x -> x1
TREE = {
    fid("root"): [(fid("a"), FOLDER), (fid("b"), DOC), (fid("s"), SHORTCUT, fid("x"), FOLDER)],
    fid("a"): [(fid("a1"), DOC), (fid("a2"), DOC)],
    fid("x"): [(fid("x1"), DOC), (fid("s"), SHORTCUT, fid("x"), FOLDER)],   # shortcut loop back to x
}


def drive_handler(readable=frozenset()):
    def handle(request: httpx.Request):
        path = request.url.path
        if path.endswith("/files"):
            parent = parse_qs(urlsplit(str(request.url)).query)["q"][0].split("'")[1]
            if parent not in TREE:
                return httpx.Response(404)
            files = []
            for entry in TREE[parent]:
                item = {"id": entry[0], "mimeType": entry[1]}
                if entry[1] == SHORTCUT:
                    item["shortcutDetails"] = {"targetId": entry[2], "targetMimeType": entry[3]}
                files.append(item)
            return httpx.Response(200, json={"files": files})
        item_id = path.rsplit("/", 1)[1]
        return httpx.Response(200, json={"id": item_id}) if item_id in readable else httpx.Response(404)
    return handle


def run(coro):
    return asyncio.run(coro)


class PureFunctions(unittest.TestCase):
    def test_parse_roots_accepts_links_and_ids(self):
        self.assertEqual(ps.parse_roots([
            "https://drive.google.com/drive/folders/1uN9WTCLbyqztcwwfoOBUrMrzIIsXJ4vF?usp=sharing",
            "1Yw_yKwg0fqB6CbmB6uRDEO-H0EqGsYFH, 1uN9WTCLbyqztcwwfoOBUrMrzIIsXJ4vF",
        ]), ["1uN9WTCLbyqztcwwfoOBUrMrzIIsXJ4vF", "1Yw_yKwg0fqB6CbmB6uRDEO-H0EqGsYFH"])
        with self.assertRaises(ps.SetError):
            ps.parse_roots(["not a folder!"])
        with self.assertRaises(ps.SetError):
            ps.parse_roots([""])

    def test_walk_finds_everything_once_and_follows_shortcuts(self):
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(drive_handler())) as client:
                return await ps.walk(client, "t", [fid("root")])
        found = run(go())
        self.assertEqual(len(found), len(set(found)))
        self.assertEqual(set(found), {fid(n) for n in ("root", "a", "b", "s", "x", "a1", "a2", "x1")})

    def test_walk_reports_missing_folder_and_cap(self):
        async def go(roots):
            async with httpx.AsyncClient(transport=httpx.MockTransport(drive_handler())) as client:
                return await ps.walk(client, "t", roots)
        with self.assertRaisesRegex(ps.SetError, "not found"):
            run(go([fid("nope")]))
        with patch.object(ps, "MAX_ITEMS", 3), self.assertRaisesRegex(ps.SetError, "more than 3"):
            run(go([fid("root")]))

    def test_unreadable_keeps_order(self):
        ids = [fid(n) for n in ("a1", "a2", "b", "x1")]
        async def go():
            handler = drive_handler(readable={fid("a2"), fid("x1")})
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await ps.unreadable(client, "t", ids)
        self.assertEqual(run(go()), [fid("a1"), fid("b")])


USER = SimpleNamespace(id=4242, email="household@example.test", is_admin=False)
FULL, LIMITED = "full@example.test", "limited@example.test"
SCOPES = {FULL: frozenset({ps.DRIVE}), LIMITED: frozenset(BROWSER_SCOPES)}


class RouteFlow(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[ps.current_user] = lambda: USER
        self.addCleanup(app.dependency_overrides.clear)
        grants = {FULL: SimpleNamespace(label=FULL), LIMITED: SimpleNamespace(label=LIMITED)}
        self.readable = set()
        patches = [
            patch.object(ps, "get_enabled_server_names", return_value=["iris"]),
            patch.object(ps, "get_user_accounts", return_value=[FULL, LIMITED]),
            patch.object(ps, "find_google_token", side_effect=lambda db, uid, acc: grants.get(acc)),
            patch.object(ps, "verified_scopes", side_effect=lambda db, g: SCOPES.get(g.label, frozenset()) if g else frozenset()),
            patch.object(ps, "mint_access_token", side_effect=self.mint),
            patch.object(ps.httpx, "AsyncClient", side_effect=lambda **kw: RealClient(
                transport=httpx.MockTransport(lambda r: drive_handler(self.readable)(r)))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.minted = []
        self.c = TestClient(app)
        self.c.delete(f"/servers/iris/picker/sets?account={LIMITED}")

    async def mint(self, client, grant, scope):
        self.minted.append((grant.label, scope))
        return "token"

    def test_build_check_batch_pick(self):
        c = self.c
        # Build with the full-access account; the limited one cannot walk.
        r = c.post("/servers/iris/picker/sets", json={"account": LIMITED, "source_account": LIMITED,
                                                      "folders": [fid("root")]})
        self.assertEqual(r.status_code, 400, r.text)
        r = c.post("/servers/iris/picker/sets", json={"account": LIMITED.upper(), "source_account": FULL,
                                                      "folders": [f"https://drive.google.com/drive/folders/{fid('root')}"]})
        self.assertEqual(r.status_code, 200, r.text)
        s = r.json()["set"]
        self.assertEqual((s["total"], s["pending"]), (8, None))
        self.assertIn((FULL, ps.DRIVE), self.minted)

        # Batch before check is refused; full-access accounts cannot be checked.
        self.assertEqual(c.get(f"/servers/iris/picker/sets/batch?account={LIMITED}").status_code, 409)
        c.post("/servers/iris/picker/sets", json={"account": FULL, "source_account": FULL, "folders": [fid("root")]})
        self.assertEqual(c.post("/servers/iris/picker/sets/check", json={"account": FULL}).status_code, 409)

        # Check: two items are already readable (created through Iris).
        self.readable = {fid("a1"), fid("root")}
        r = c.post("/servers/iris/picker/sets/check", json={"account": LIMITED})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["set"]["pending"], r.json()["set"]["batches"]), (6, 1))
        self.assertIn((LIMITED, ps.DRIVE_FILE), self.minted)

        batch = c.get(f"/servers/iris/picker/sets/batch?account={LIMITED}").json()
        self.assertEqual(len(batch["ids"]), 6)
        self.assertNotIn(fid("a1"), batch["ids"])

        # The user picks; Google now reports all but one readable. IDs outside the set are ignored.
        self.readable |= set(batch["ids"]) - {fid("b")}
        r = c.post("/servers/iris/picker/sets/picked", json={"account": LIMITED, "ids": batch["ids"] + ["zzzzzzzzzzzz"]})
        self.assertEqual(r.json()["set"]["pending"], 1)
        self.assertEqual(c.get(f"/servers/iris/picker/sets/batch?account={LIMITED}").json()["ids"], [fid("b")])

        listing = c.get("/servers/iris/picker/sets").json()
        self.assertEqual(listing["batch_size"], 100)
        self.assertEqual(listing["sets"][LIMITED]["pending"], 1)

    def test_batches_are_100(self):
        ids = [f"id{n:010d}" for n in range(250)]
        with patch.object(ps, "walk", return_value=ids):
            self.c.post("/servers/iris/picker/sets", json={"account": LIMITED, "source_account": FULL,
                                                           "folders": [fid("root")]})
        self.readable = set()
        s = self.c.post("/servers/iris/picker/sets/check", json={"account": LIMITED}).json()["set"]
        self.assertEqual((s["pending"], s["batches"]), (250, 3))
        batch = self.c.get(f"/servers/iris/picker/sets/batch?account={LIMITED}").json()
        self.assertEqual((len(batch["ids"]), batch["ids"][0], batch["batches"]), (100, ids[0], 3))

    def test_unknown_account_is_refused(self):
        r = self.c.post("/servers/iris/picker/sets", json={"account": "stranger@example.test",
                                                           "source_account": FULL, "folders": [fid("root")]})
        self.assertEqual(r.status_code, 404)


if __name__ == "__main__":
    unittest.main()

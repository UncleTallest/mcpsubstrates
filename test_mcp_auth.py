"""/mcp requires a token (401 + resource_metadata) and registration grants every advertised scope."""
import os
os.environ.setdefault("SECRET_KEY", "test"); os.environ.setdefault("GOOGLE_CLIENT_ID", "x"); os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
from fastapi.testclient import TestClient
from app.database import init_db
init_db()
from app.main import app

c = TestClient(app)
init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
r = c.post("/mcp/", json=init, headers={"Accept": "application/json, text/event-stream"})
print(r.status_code, r.headers.get("www-authenticate"))
assert r.status_code == 401 and 'resource_metadata="' in r.headers["www-authenticate"]
assert "/.well-known/oauth-protected-resource/mcp" in r.headers["www-authenticate"]
r = c.post("/mcp/", json=init, headers={"Accept": "application/json, text/event-stream", "Authorization": "Bearer nope"})
assert r.status_code == 401, r.status_code
reg = c.post("/register", json={"redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/test"],
                                "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                                "response_types": ["code"], "client_name": "probe"})
print(reg.status_code, reg.json().get("scope"))
assert reg.status_code == 201 and set(reg.json()["scope"].split()) == {"mcp:tools", "mcp:read"}
cid = reg.json()["client_id"]
a = c.get("/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": "https://oauth-redirect.googleusercontent.com/r/test",
                                "scope": "mcp:tools mcp:read", "code_challenge": "x" * 43, "code_challenge_method": "S256", "state": "s",
                                "resource": "https://mcpsubstrates.uncletallest-productions.org/mcp"}, follow_redirects=False)
print(a.status_code, a.headers.get("location", "")[:90])
assert a.status_code in (302, 307) and "error=" not in a.headers["location"]
for path in ("/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp"):
    d = c.get(path).json()
    print(path, d.get("issuer"), d.get("authorization_servers"), d.get("resource"))
    assert not str(d.get("issuer", "x")).endswith("/")
    assert all(not u.endswith("/") for u in d.get("authorization_servers", []))
md = c.get("/.well-known/oauth-authorization-server").json()
assert md["token_endpoint"].endswith("/token") and md["registration_endpoint"].endswith("/register")
print("MCP-AUTH-OK")

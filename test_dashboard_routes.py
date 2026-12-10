import os
os.environ.setdefault("SECRET_KEY", "test"); os.environ.setdefault("GOOGLE_CLIENT_ID", "x"); os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
from fastapi.testclient import TestClient
from app.database import init_db
init_db()
from app.main import app
c = TestClient(app)
def show(path, method="get", **kw):
    r = getattr(c, method)(path, **kw); print(r.status_code, path, r.headers.get("cache-control"), r.headers.get("content-type")); return r
r = show("/dashboard"); assert r.status_code == 200 and "iris-drive-picker.js" in r.text and "calendar_owned_write" in r.text
for a in ("iris-drive-picker.js", "shell-theme.css", "shell-theme.js"):
    r = show("/assets/" + a); assert r.status_code == 200
assert show("/assets/../main.py").status_code == 404
assert show("/assets/main.py").status_code == 404
r = show("/login"); assert r.status_code == 200 and "shell-theme.css" in r.text and "auth-heading" in r.text and r.headers["cache-control"] == "no-store"
r = show("/request-access"); assert "shell-theme-toggle" in r.text
assert show("/servers/iris/picker/config").status_code == 401
assert show("/servers/iris/picker/token", "post", json={"account": "x"}).status_code == 401
assert "irisPreparedFileIds" in c.get("/assets/iris-drive-picker.js").text
print("SMOKE-OK")

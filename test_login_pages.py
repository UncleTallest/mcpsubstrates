"""Login and request-access pages: URL and form values are escaped, and the sign-up links are present."""
import os
os.environ.setdefault("SECRET_KEY", "test"); os.environ.setdefault("GOOGLE_CLIENT_ID", "x"); os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
from urllib.parse import quote

from fastapi.testclient import TestClient
from app.database import init_db
init_db()
from app.main import app
from app import login

c = TestClient(app)
PAYLOAD = '"><script>alert(1)</script><img src=x onerror=alert(2) x="'

# Reflected values on GET
r = c.get("/request-access?session=" + quote(PAYLOAD) + "&email=" + quote(PAYLOAD))
assert r.status_code == 200
assert "<script>alert(1)" not in r.text and "<img src=x" not in r.text, "request-access reflects raw HTML"
assert "&lt;script&gt;" in r.text
r = c.get("/login?session=" + quote(PAYLOAD))
assert r.status_code == 200
assert "<script>alert(1)" not in r.text and "<img src=x" not in r.text, "login reflects raw HTML"

# Form values echoed back on POST errors
r = c.post("/login", data={"session": PAYLOAD, "mode": "login';alert(3);//", "email": PAYLOAD, "password": "x"})
assert "<script>alert(1)" not in r.text and "alert(3)" not in r.text, "login POST echoes raw values"
r = c.post("/request-access", data={"session": "s", "email": "", "message": "</textarea><script>alert(4)</script>"})
assert "<script>alert(4)" not in r.text, "request-access echoes raw message"

# Sign-up links: both paths offered, session carried through
page = login._render_login(session="abc", email="t@example.test")
assert "Request access" in page and "Create your account" in page
assert "/request-access?session=abc&amp;email=t%40example.test" in page
assert 'id="toggle-register" hidden' in page and 'id="toggle-login">' in page
reg = login._render_login(session="abc", mode="register")
assert 'id="toggle-login" hidden' in reg and 'value="register"' in reg
assert 'value="login"' in login._render_login(session="abc", mode="anything-else")
assert "/login?session=abc" in login._render_request(session="abc")
assert "shell-theme-toggle" in page   # deploy private check relies on this
print("LOGIN-PAGES-OK")

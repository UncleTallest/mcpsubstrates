"""Serve the existing OAuth routes with the shared site theme on the auth forms."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse

from app import login
from app.mcp_transport import get_root_auth_routes

root = Path(__file__).resolve().parent
toggle = '<button type="button" class="shell-theme-toggle" aria-label="Day mode" aria-pressed="false">◐</button>'


def themed(template):
    template = template.replace(
        "</head>", '<link rel="stylesheet" href="/assets/shell-theme.css">\n'
        '<script src="/assets/shell-theme.js"></script>\n</head>',
    )
    return template.replace(
        "<h1>MCPSubstrates</h1>",
        '<div class="auth-heading"><h1>MCPSubstrates</h1>' + toggle + "</div>",
    )


login._LOGIN_HTML = themed(login._LOGIN_HTML)
login._REQUEST_HTML = themed(login._REQUEST_HTML)
login._REQUEST_SENT_HTML = themed(login._REQUEST_SENT_HTML)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(login.router)
for route in get_root_auth_routes():
    app.routes.insert(0, route)


@app.middleware("http")
async def prevent_auth_document_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/login", "/request-access"}:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/assets/shell-theme.css")
def stylesheet():
    return FileResponse(root / "shell-theme.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/assets/shell-theme.js")
def script():
    return FileResponse(root / "shell-theme.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

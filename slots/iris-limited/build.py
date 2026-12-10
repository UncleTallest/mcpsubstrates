"""Generate the rollout overlays from the active pilot release sources."""
from pathlib import Path

root = Path(__file__).resolve().parent
pilot = root.parent / "iris-drive-file-hosted"
picker = root.parent / "iris-drive-picker-dashboard"
appearance = root.parent / "mcpsubstrates-navigation-polish"


def change(source, old, new):
    assert source.count(old) == 1, old
    return source.replace(old, new, 1)


oauth = (pilot / "google_oauth.py").read_text()
oauth = change(oauth, "import os\n", "import hashlib\nimport os\n")
oauth = change(oauth, "from urllib.parse import urlencode", "from datetime import datetime\nfrom urllib.parse import urlencode")
oauth = change(oauth, """NARROW_CONNECT = "drive_file_pilot"
NARROW_SCOPES = frozenset({AUTH + "drive.file", EMAIL})
BROAD_SCOPES = BASE_SCOPES - {EMAIL}""", """from .limited_drive import (
    ALLOWED_OFFLINE_SCOPES, CONNECT, MIGRATE, PILOT_CONNECT, can_migrate,
    is_limited, limited_scopes, opt_in_allowed,
)
from .registry import get_enabled_server_names""" )
oauth = change(oauth, "from .google_scopes import AUTH, BASE_SCOPES, EMAIL, FEATURE_SCOPES,", "from .google_scopes import FEATURE_SCOPES,")
oauth = change(oauth, """    # Try new SDK tokens
    from .oauth_provider import MCPSubstratesOAuthProvider
    import asyncio

    provider = MCPSubstratesOAuthProvider()

""", "")
oauth = change(oauth, "legacy = db.query(OAuthToken).filter(OAuthToken.access_token == token).first()", """legacy = db.query(OAuthToken).filter(
        OAuthToken.access_token == token, OAuthToken.expires_at > datetime.utcnow(),
    ).first()""")
start = oauth.index("    if feature is not None and feature not in FEATURE_SCOPES:")
end = oauth.index("    if account:\n        params", start)
oauth = oauth[:start] + '''    if feature in {CONNECT, MIGRATE}:
        if not opt_in_allowed(user):
            raise HTTPException(status_code=403, detail="Limited Drive opt-in is being verified by the operator")
        if "iris" not in get_enabled_server_names(db, user):
            raise HTTPException(status_code=403, detail="Enable Iris before connecting to Google")
    if feature is not None and feature not in (FEATURE_SCOPES.keys() | {CONNECT, MIGRATE}):
        raise HTTPException(status_code=400, detail="Unknown Google feature")
    account = account.strip() if account else None
    if feature == CONNECT and account:
        raise HTTPException(status_code=400, detail="Use the account card to switch an existing connection")
    if feature and feature != CONNECT and not account:
        raise HTTPException(status_code=400, detail="Choose a connected Google account")

    linked = find_google_token(db, user.id, account) if account else None
    if account and linked is None:
        raise HTTPException(status_code=404, detail="Google account is not connected")
    if linked:
        account = linked.account_label

    if request.query_params.get("release_check") == "1" and not user.is_admin:
        raise HTTPException(status_code=403, detail="Deployment verification requires an admin")

    previous = verified_scopes(db, linked)
    pending_feature = feature or "base_connect"
    if feature == MIGRATE:
        if not can_migrate(previous):
            raise HTTPException(status_code=409, detail="Reconnect to verify the current Google grant before switching")
        # Pin migration consent to the existing encrypted credential without putting secrets in OAuth state.
        pending_feature = f"{MIGRATE}:{hashlib.sha256(linked.env_value.encode()).hexdigest()}"

    limited = feature in {CONNECT, MIGRATE} or is_limited(previous)
    scopes = limited_scopes(previous, feature) if limited else request_scopes(feature)
    nonce = store_feature_state(db, user.id, pending_feature, account or "")

    params = {
        "client_id": client_id,
        "redirect_uri": _get_redirect_uri(request),
        "response_type": "code",
        "scope": " ".join(sorted(scopes)),
        "access_type": "offline",
        "include_granted_scopes": "false" if limited else "true",
        "prompt": "consent" if limited or not feature else "select_account",
        "state": nonce,
    }

''' + oauth[end:]

start = oauth.index('            feature = pending.get("feature")')
end = oauth.index('            if narrow or not refresh_token:', start)
oauth = oauth[:start] + '''            feature, _, pinned_token = pending.get("feature", "").partition(":")
            new_connection = feature in {CONNECT, PILOT_CONNECT}
            migration = feature == MIGRATE
            previous = verified_scopes(db, existing)
            if target and existing is None and not new_connection:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=account_disconnected")
            if new_connection and existing is not None:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=account_already_connected")
            if migration and (not target or not can_migrate(previous)
                              or hashlib.sha256(existing.env_value.encode()).hexdigest() != pinned_token):
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=account_changed")
            expected_token = existing.env_value if existing else None
            narrow = new_connection or migration or is_limited(previous)
            required = (limited_scopes(previous, feature) if narrow
                        else required_offline_scopes(feature, previous))
            grants = granted_scopes(tokens)
            if not required.issubset(grants) or (narrow and not grants <= ALLOWED_OFFLINE_SCOPES):
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=scopes_not_granted")

            if (new_connection or migration) and not refresh_token:
                return RedirectResponse(url=f"{dashboard_url}?oauth_error=no_refresh_token")
''' + oauth[end:]
oauth = change(oauth, "if not required.issubset(grants) or (narrow and grants & BROAD_SCOPES):",
               "if not required.issubset(grants) or (narrow and not grants <= ALLOWED_OFFLINE_SCOPES):")
(root / "google_oauth.py").write_text(oauth)

app = (picker / "picker_app.py").read_text()
app = change(app, "Pilot dashboard", "Iris dashboard")
app = change(app, "from app.google_scopes import AUTH, EMAIL, granted_scopes", "from app.google_scopes import granted_scopes\nfrom app.limited_drive import BROWSER_SCOPES, DRIVE_FILE, can_migrate, is_limited, opt_in_allowed")
app = change(app, "from app.registry import get_enabled_server_names", "from app.registry import get_enabled_server_names, get_user_accounts\nfrom app.google_oauth import router as google_oauth_router")
app = change(app, "provider = MCPSubstratesOAuthProvider()", "provider = MCPSubstratesOAuthProvider()\napp.include_router(google_oauth_router)")
app = change(app, '@app.get("/assets/iris-drive-picker.js")', '''@app.get("/assets/site.css")
def site_styles():
    return FileResponse(ASSETS / "site.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/assets/shell-theme.css")
def shell_styles():
    return FileResponse(ASSETS / "shell-theme.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/assets/iris-drive-picker.js")''')
app = change(app, 'DRIVE_FILE = AUTH + "drive.file"\nPICKER_SCOPES = {DRIVE_FILE, EMAIL, "openid"}\n', "")
start = app.index("def picker_grant(user, db):")
end = app.index("class PickerRequest", start)
app = app[:start] + '''@app.get("/servers/iris/picker/config")
def picker_config(user: User = Depends(current_user), db: Session = Depends(get_db)):
    enabled = "iris" in get_enabled_server_names(db, user)
    accounts = {}
    if enabled:
        for account in get_user_accounts(db, user, "iris"):
            scopes = verified_scopes(db, find_google_token(db, user.id, account))
            if is_limited(scopes):
                accounts[account] = "limited"
            elif opt_in_allowed(user) and can_migrate(scopes):
                accounts[account] = "can_migrate"
    return JSONResponse({"enabled": enabled and opt_in_allowed(user), "accounts": accounts},
                        headers={"Cache-Control": "no-store"})


''' + app[end:]
app = change(app, '''    grant = picker_grant(user, db)
    if grant is None or grant.account_label.casefold() != payload.account.casefold():
        raise HTTPException(403, "Drive Picker is available only for the connected limited-scope pilot account")''',
             '''    grant = find_google_token(db, user.id, payload.account.strip())
    if "iris" not in get_enabled_server_names(db, user) or not is_limited(verified_scopes(db, grant)):
        raise HTTPException(403, "Choose a connected Google account with limited Drive access")''')
app = change(app, "scopes <= PICKER_SCOPES", "scopes <= BROWSER_SCOPES")
(root / "picker_app.py").write_text(app)

dashboard = (appearance / "dashboard.html").read_text()
dashboard = change(dashboard, "let irisPickerAccount;", "let irisPicker;")
dashboard = change(dashboard, "    irisPickerAccount = pickerData?.account;\n    const snapshot = JSON.stringify([serversData.servers, irisPickerAccount]);",
                   "    irisPicker = pickerData;\n    const snapshot = JSON.stringify([serversData.servers, irisPicker]);")
dashboard = change(dashboard, """            (s.name === 'iris' && account === irisPickerAccount
              ? '<button type="button" class="set-btn" data-iris-drive-picker="' +
                  encodeURIComponent(account) + '">Choose Drive files</button>'
              : '') +""", """            (s.name === 'iris' ? driveAccessButtons(account) : '') +""")
dashboard = change(dashboard, "      tokenSection = '<div class=\"token-section\">' + accountsHtml + addBtn + '</div>' + tokenSection;",
                   """      const limitedBtn = s.name === 'iris' && irisPicker?.enabled
        ? '<button type="button" class="set-btn account-connect" data-google-feature="drive_file_connect" ' +
          'data-google-account="">Connect with limited Drive access</button>'
        : '';
      tokenSection = '<div class="token-section">' + accountsHtml + '<div class="account-actions">' +
        addBtn + limitedBtn + '</div></div>' + tokenSection;""")
dashboard = change(dashboard, "function googleFeatureButtons(account, connected) {", """function driveAccessButtons(account) {
  const status = irisPicker?.accounts?.[account];
  if (status === 'limited') {
    return '<button type="button" class="set-btn" data-iris-drive-picker="' +
      encodeURIComponent(account) + '">Choose Drive files</button>';
  }
  if (status === 'can_migrate') {
    return '<button type="button" class="set-btn" data-google-feature="drive_file_migrate" data-google-account="' +
      encodeURIComponent(account) + '">Switch to limited Drive access</button>';
  }
  return '';
}

function googleFeatureButtons(account, connected) {""")
(root / "dashboard.html").write_text(dashboard)
(root / "dashboard.js").write_text(dashboard.split("<script>",1)[1].split("</script>",1)[0])

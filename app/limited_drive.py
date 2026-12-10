"""Scope rules for the limited Iris connection and browser Picker."""
import os

from app.google_scopes import AUTH, BASE_SCOPES, EMAIL, FEATURE_SCOPES

DRIVE_FILE = AUTH + "drive.file"
NARROW_SCOPES = frozenset({DRIVE_FILE, EMAIL})
BROWSER_SCOPES = NARROW_SCOPES | {"openid"}
BROAD_SCOPES = BASE_SCOPES - {EMAIL}
OPTIONAL_SCOPES = frozenset().union(*FEATURE_SCOPES.values())
MIGRATABLE_SCOPES = BASE_SCOPES | BROWSER_SCOPES | OPTIONAL_SCOPES
ALLOWED_OFFLINE_SCOPES = BROWSER_SCOPES | OPTIONAL_SCOPES
CONNECT = "drive_file_connect"
MIGRATE = "drive_file_migrate"
PILOT_CONNECT = "drive_file_pilot"


def is_limited(scopes):
    return NARROW_SCOPES <= scopes <= ALLOWED_OFFLINE_SCOPES


def can_migrate(scopes):
    return EMAIL in scopes and bool(scopes & BROAD_SCOPES) and scopes <= MIGRATABLE_SCOPES


def limited_scopes(previous, feature=None):
    return NARROW_SCOPES | (previous & OPTIONAL_SCOPES) | FEATURE_SCOPES.get(feature, frozenset())

def opt_in_allowed(user):
    """Who may switch their own accounts to limited Drive access (and use the opt-in dashboard controls).

    Admins, and anyone allowed to keep full Drive (IRIS_BROAD_DRIVE_USERS): if you may keep it, you may give it up
    (12-10, so Tam's household can switch its own accounts). Everyone else connects limited from the start.
    """
    return (os.environ.get("IRIS_LIMITED_OPT_IN_ADMIN_ONLY", "1") == "0" or bool(user.is_admin)
            or broad_drive_allowed(user))


def broad_drive_allowed(user):
    """Who may still connect a Google account with full Drive access (12-09 policy).

    Admins, plus the MCPSubstrates sign-in emails in IRIS_BROAD_DRIVE_USERS (comma list). Everyone else gets
    limited Drive access (drive.file) when connecting a new account. Lift when Iris moves to production.
    """
    allowed = {e.strip().casefold() for e in os.environ.get("IRIS_BROAD_DRIVE_USERS", "").split(",") if e.strip()}
    return bool(user.is_admin) or (getattr(user, "email", "") or "").casefold() in allowed

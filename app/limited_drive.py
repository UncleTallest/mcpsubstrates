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
    return os.environ.get("IRIS_LIMITED_OPT_IN_ADMIN_ONLY", "1") == "0" or user.is_admin

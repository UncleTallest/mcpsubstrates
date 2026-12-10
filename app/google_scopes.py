"""Scope requests and offline-grant verification for Iris Google accounts."""

AUTH = "https://www.googleapis.com/auth/"
EMAIL = AUTH + "userinfo.email"
BASE_SCOPES = frozenset({AUTH + "drive", AUTH + "spreadsheets", EMAIL})
FEATURE_SCOPES = {
    "photos_picker": frozenset({AUTH + "photospicker.mediaitems.readonly"}),
    "calendar_owned_write": frozenset({AUTH + "calendar.events.owned"}),
    "calendar_read": frozenset({AUTH + "calendar.calendarlist.readonly", AUTH + "calendar.events.readonly"}),
}


def request_scopes(feature: str | None) -> frozenset[str]:
    if not feature:
        return BASE_SCOPES
    return FEATURE_SCOPES[feature] | {EMAIL}


def granted_scopes(payload: dict) -> frozenset[str]:
    scopes = payload.get("scope")
    return frozenset(scopes.split()) if isinstance(scopes, str) else frozenset()


def required_offline_scopes(feature: str | None, previous: frozenset[str]) -> frozenset[str]:
    return BASE_SCOPES | previous | FEATURE_SCOPES.get(feature, frozenset())

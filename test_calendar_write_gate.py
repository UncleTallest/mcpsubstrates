"""Calendar write tools (create, update, delete) all need the account's event-write consent."""
import os
os.environ.setdefault("SECRET_KEY", "test")
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import registry
from app.google_scopes import FEATURE_SCOPES

USER = SimpleNamespace(id=1, email="u@example.test", is_admin=False)
IRIS = SimpleNamespace(name="iris", token_env_keys="GOOGLE_REFRESH_TOKEN")
ACCOUNT = "cal@example.test"


def resolve(tool, granted):
    with patch.object(registry, "get_server_extra", return_value={"require_account": True}), \
         patch.object(registry, "get_user_accounts", return_value=[ACCOUNT]), \
         patch.object(registry, "get_user_tokens", return_value={"GOOGLE_REFRESH_TOKEN": "t"}), \
         patch.object(registry, "find_google_token", return_value=object()), \
         patch.object(registry, "verified_scopes", return_value=frozenset(granted)):
        return registry.resolve_tool_tokens(None, USER, IRIS, tool, {"account": ACCOUNT, "calendarId": "primary"})


class CalendarWriteGate(unittest.TestCase):
    def test_every_write_tool_needs_event_write_consent(self):
        for tool in ("iris_calendar_create_event", "iris_calendar_update_event", "iris_calendar_delete_event"):
            with self.subTest(tool=tool):
                with self.assertRaisesRegex(ValueError, "requires separate consent"):
                    resolve(tool, FEATURE_SCOPES["calendar_read"])
                self.assertEqual(resolve(tool, FEATURE_SCOPES["calendar_owned_write"]), {"GOOGLE_REFRESH_TOKEN": "t"})

    def test_reading_needs_no_write_consent(self):
        self.assertEqual(resolve("iris_calendar_list_events", frozenset()), {"GOOGLE_REFRESH_TOKEN": "t"})


if __name__ == "__main__":
    unittest.main()

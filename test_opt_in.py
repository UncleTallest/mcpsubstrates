"""Who may switch their own Iris accounts to limited Drive access (12-10: the full-Drive allow-list may too)."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.limited_drive import opt_in_allowed

ADMIN = SimpleNamespace(email="admin@example.test", is_admin=True)
HOUSEHOLD = SimpleNamespace(email="Household@Example.test", is_admin=False)
TESTER = SimpleNamespace(email="tester@example.test", is_admin=False)


class OptIn(unittest.TestCase):
    def test_admins_and_allow_listed_users_may_switch(self):
        env = {"IRIS_BROAD_DRIVE_USERS": "household@example.test, other@example.test"}
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("IRIS_LIMITED_OPT_IN_ADMIN_ONLY", None)
            self.assertTrue(opt_in_allowed(ADMIN))
            self.assertTrue(opt_in_allowed(HOUSEHOLD))      # case-insensitive
            self.assertFalse(opt_in_allowed(TESTER))        # testers are limited from the start anyway

    def test_global_switch_still_opens_it_to_everyone(self):
        with patch.dict(os.environ, {"IRIS_LIMITED_OPT_IN_ADMIN_ONLY": "0", "IRIS_BROAD_DRIVE_USERS": ""}):
            self.assertTrue(opt_in_allowed(TESTER))


if __name__ == "__main__":
    unittest.main()

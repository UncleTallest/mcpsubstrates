import os
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base, MCPServer, User, UserServer
from app.registry import can_access_server, get_enabled_server_names


class PublicToolPolicy(unittest.TestCase):
    @patch.dict(os.environ, {"MCP_TRUSTED_PILOT_EMAILS": " Pilot@Example.org "})
    def test_policy_for_anonymous_members_and_trusted_users(self):
        member = User(email="member@example.org", is_admin=False)
        pilot = User(email="pilot@example.org", is_admin=False)
        admin = User(email="admin@example.org", is_admin=True)
        for public in ("iris", "github"):
            self.assertTrue(can_access_server(public))
            self.assertTrue(can_access_server(public, member))
        for private in ("forgejo", "obsidian", "argus", "future"):
            self.assertFalse(can_access_server(private))
            self.assertFalse(can_access_server(private, member))
            self.assertTrue(can_access_server(private, pilot))
            self.assertTrue(can_access_server(private, admin))

    @patch.dict(os.environ, {"MCP_TRUSTED_PILOT_EMAILS": ""})
    def test_old_enablement_cannot_bypass_policy(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(email="member@example.org", is_admin=False)
            iris = MCPServer(name="iris", display_name="Iris", endpoint="", tools_prefix="iris_", enabled=True)
            github = MCPServer(name="github", display_name="GitHub", endpoint="", tools_prefix="github_", enabled=True)
            forgejo = MCPServer(name="forgejo", display_name="Forgejo", endpoint="", tools_prefix="forgejo_", enabled=True)
            db.add_all([user, iris, github, forgejo])
            db.flush()
            db.add(UserServer(user_id=user.id, server_id=forgejo.id, enabled=True))
            db.flush()
            self.assertEqual(set(get_enabled_server_names(db, user)), {"iris", "github"})

"""Regression coverage for account selection and subprocess MCP frames."""

import base64
import hashlib
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import registry
from app.subprocess_manager import ServerConfig, SubprocessManager


class AccountSelectionTests(unittest.TestCase):
    def setUp(self):
        self.user = object()
        self.db = object()
        self.server = SimpleNamespace(name="iris", token_env_keys="GOOGLE_REFRESH_TOKEN")
        self.labels = ["Work@example.com", "personal@example.com"]
        self.token = {"GOOGLE_REFRESH_TOKEN": "fixture"}
        for fixture in (
            patch.object(registry, "_server_extra", {"iris": {"require_account": True}}),
            patch.object(registry, "get_user_accounts", return_value=self.labels),
        ):
            fixture.start()
            self.addCleanup(fixture.stop)
        fixture = patch.object(registry, "get_user_tokens", return_value=self.token)
        self.lookup = fixture.start()
        self.addCleanup(fixture.stop)

    def resolve(self, args):
        return registry.resolve_tool_tokens(self.db, self.user, self.server, "iris_drive_read", args)

    def test_exact_email_and_shorthand_forward_only_non_selector_arguments(self):
        for selector in (" Work@ ", "work@EXAMPLE.com"):
            with self.subTest(selector=selector):
                args = {"account": selector, "path": "archive/work@"}
                self.assertEqual(self.resolve(args), self.token)
                self.assertEqual(args, {"path": "archive/work@"})
                registry.get_user_accounts.assert_called_with(self.db, self.user, "iris")
                self.lookup.assert_called_with(self.db, self.user, "iris", account_label="Work@example.com")

    def test_unresolved_selector_never_loads_credentials(self):
        self.labels[:] = ["Work@example.com"]
        for selector, error in ((None, "Missing"), ("", "Missing"), ("other@", "Unknown"), (1, "string")):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, error):
                self.resolve({"account": selector})
        self.labels.append("work@another.example")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.resolve({"account": "work@"})
        self.lookup.assert_not_called()

    def test_selected_account_with_empty_credential_fails(self):
        self.lookup.return_value = {"GOOGLE_REFRESH_TOKEN": ""}
        with self.assertRaisesRegex(ValueError, "Missing required tokens"):
            self.resolve({"account": "work@"})

    def test_hub_advertises_account_for_backend_schema_without_it(self):
        schema = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
        tool = SimpleNamespace(server_name="iris", input_schema=schema)
        published = registry.tool_input_schema(tool)
        self.assertEqual(published["required"], ["path", "account"])
        self.assertIn("work@", published["properties"]["account"]["description"])
        self.assertNotIn("account", schema["properties"])


_BACKEND = """
import base64
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    result = {}
    if request["method"] == "tools/call":
        size = request["params"]["arguments"]["size"]
        # Fill more than an OS pipe buffer to catch a blocked stderr reader.
        sys.stderr.write("diagnostic" * 32_768)
        content = base64.b64encode(b"z" * size).decode()
        result = {"content": [{"type": "text", "text": json.dumps({"content": content})}]}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
"""


class StdioFrameTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, size):
        config = ServerConfig(
            name="fixture", display_name="Fixture", description="", tools_prefix="fixture_",
            command=[sys.executable, "-u", "-c", _BACKEND],
        )
        return await SubprocessManager()._call_subprocess(config, "fixture_read", {"size": size})

    async def test_zip_sized_frame_survives_stdio(self):
        size = 1_142_948
        result = await self.call(size)
        encoded = json.loads(result["content"][0]["text"])["content"]
        self.assertEqual(hashlib.sha256(base64.b64decode(encoded)).digest(), hashlib.sha256(b"z" * size).digest())

    async def test_oversized_frame_returns_a_transport_error(self):
        result = await self.call(2 * 1024 * 1024)
        self.assertIn("MCP frame limit", result["error"])

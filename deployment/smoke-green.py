"""Verify the private candidate through the MCP endpoint inside its container."""

import argparse
import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def check(account, folder_id, expected_child, token):
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client("http://127.0.0.1:8000/mcp", headers=headers) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            listing = await session.list_tools()
            if not any(tool.name == "iris_drive_list" for tool in listing.tools):
                raise RuntimeError("Authenticated discovery did not include iris_drive_list")
            result = await session.call_tool("iris_drive_list", {"account": account, "parentId": folder_id})
            try:
                data = json.loads(result.content[0].text)
                found = any(item["id"] == expected_child for item in data["items"])
            except (AttributeError, IndexError, KeyError, TypeError, ValueError):
                found = False
            if result.isError or not found:
                raise RuntimeError("Authenticated Iris listing did not return the expected fixture")
    print("Private candidate passed MCP discovery and authenticated Iris listing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--folder-id", required=True)
    parser.add_argument("--expected-child-id", required=True)
    args = parser.parse_args()
    token = sys.stdin.readline().strip()
    if not token or any(char.isspace() for char in token):
        parser.error("pass a valid hub bearer token on stdin")
    try:
        asyncio.run(asyncio.wait_for(check(args.account, args.folder_id, args.expected_child_id, token), timeout=90))
    except Exception as exc:
        print(f"Candidate smoke test failed ({type(exc).__name__}). Check candidate startup, credentials, and fixture access.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()

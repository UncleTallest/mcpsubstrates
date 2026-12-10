#!/usr/bin/env python3
"""Refresh the tool inventory from an authenticated operator GET /servers response."""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

SERVER_GUIDES = {
    "argus": "Argus",
    "forgejo": "Forgejo",
    "github": "GitHub",
    "iris": "Iris",
    "obsidian": "Obsidian",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--color", required=True, help="Color reported by the public health endpoint")
    parser.add_argument("--expected-total", required=True, type=int, help="tools_discovered from /health")
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="Verification date, YYYY-MM-DD")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.color):
        parser.error("Invalid deployment color")

    entries = json.load(sys.stdin)["servers"]
    counts = {entry["name"]: entry["tools_count"] for entry in entries}
    if len(entries) != len(counts) or set(counts) != set(SERVER_GUIDES):
        parser.error("Expected one discovery entry per documented server. Use operator discovery and review any catalog additions.")
    if any(type(count) is not int or count < 0 for count in counts.values()):
        parser.error("Expected nonnegative integer tool counts")
    total = sum(counts.values())
    if total != args.expected_total:
        parser.error(f"Discovery reports {total} tools, but /health reports {args.expected_total}")

    output = Path(__file__).with_name("TOOL-COUNTS.md")
    rows = [
        "| MCP server | Tools |",
        "| --- | ---: |",
        *[f"| [{label}]({name}.md) | {counts[name]} |" for name, label in SERVER_GUIDES.items()],
        f"| **Total** | **{total}** |",
    ]
    chart = "\n".join(rows) + "\n"
    if output.exists() and chart in output.read_text():
        print("No tool count change.")
        return
    output.write_text(
        "# MCPSubstrates tool inventory\n\n"
        f"Counts last recorded on {args.date} from the live `{args.color}` deployment. "
        "These are hub-wide discovery totals. Individual accounts see the servers allowed "
        "by their access policy and enabled for them.\n\n"
        + chart
        + "\n[Refresh this chart during release verification](../TESTING-TO-PRODUCTION.md#refresh-the-tool-counts).\n",
        encoding="utf-8",
    )
    print(f"Updated {output.name} with {total} tools.")


if __name__ == "__main__":
    main()

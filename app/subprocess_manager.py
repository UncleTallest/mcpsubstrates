"""
MCP Server Subprocess Manager

Spawns backend MCP servers as subprocesses, discovers tools via JSON-RPC
over stdio, and routes tool calls to the appropriate server.

Architecture:
  - Discovery: spawn server, send initialize + tools/list, cache schemas, kill
  - Execution: spawn server on-demand (or from pool), send tools/call, return result
  - Agnostic: any MCP server that speaks JSON-RPC over stdio works, regardless
    of language or framework
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# How long to wait for a subprocess response during discovery
DISCOVERY_TIMEOUT = float(os.getenv("MCP_DISCOVERY_TIMEOUT", "10"))
# How long to wait for a tool call response
CALL_TIMEOUT = float(os.getenv("MCP_CALL_TIMEOUT", "30"))


@dataclass
class ServerConfig:
    """Configuration for a backend MCP server."""
    name: str                   # unique identifier (e.g. "forgejo")
    display_name: str           # human-readable (e.g. "Forgejo")
    description: str
    command: list[str]          # e.g. ["python3", "/path/to/forgejo_mcp.py"]
    tools_prefix: str           # e.g. "forgejo_"
    env: dict[str, str] = field(default_factory=dict)  # extra env vars
    enabled: bool = True


@dataclass
class DiscoveredTool:
    """A tool discovered from a backend server."""
    name: str
    description: str
    input_schema: dict
    server_name: str            # which ServerConfig this came from


class SubprocessManager:
    """
    Manages backend MCP server subprocesses.

    Lifecycle:
      1. discover_all() — spawn each server, get its tool list, tear down
      2. get_tools(server_names) — return cached tool schemas
      3. call_tool(tool_name, arguments) — spawn server, route call, return result
    """

    def __init__(self):
        self._configs: dict[str, ServerConfig] = {}
        self._tools: dict[str, DiscoveredTool] = {}  # tool_name -> DiscoveredTool
        self._server_tools: dict[str, list[str]] = {}  # server_name -> [tool_names]

    def register(self, config: ServerConfig):
        """Register a server config (does not start discovery)."""
        self._configs[config.name] = config
        logger.info(f"Registered server config: {config.name} ({config.command})")

    async def discover_all(self) -> dict[str, list[DiscoveredTool]]:
        """
        Discover tools from all registered+enabled servers.
        Returns {server_name: [tools]}.
        """
        results = {}
        for name, config in self._configs.items():
            if not config.enabled:
                logger.info(f"Skipping disabled server: {name}")
                continue
            try:
                tools = await self._discover_server(config)
                results[name] = tools
                self._server_tools[name] = [t.name for t in tools]
                for tool in tools:
                    self._tools[tool.name] = tool
                logger.info(f"Discovered {len(tools)} tools from {name}")
            except Exception as e:
                logger.error(f"Discovery failed for {name}: {e}")
                results[name] = []
        return results

    async def _discover_server(self, config: ServerConfig) -> list[DiscoveredTool]:
        """Spawn a server, discover its tools, shut it down."""
        env = {**os.environ, **config.env}
        proc = await asyncio.create_subprocess_exec(
            *config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )

        try:
            # Initialize
            init_resp = await self._jsonrpc_call(proc, 1, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcpsubstrates", "version": "0.1.0"}
            })
            logger.debug(f"[{config.name}] init: {init_resp.get('result', {}).get('serverInfo', {})}")

            # Send initialized notification
            await self._jsonrpc_notify(proc, "notifications/initialized")

            # Get tools
            tools_resp = await self._jsonrpc_call(proc, 2, "tools/list", {})
            raw_tools = tools_resp.get("result", {}).get("tools", [])

            tools = []
            for t in raw_tools:
                tools.append(DiscoveredTool(
                    name=t["name"],
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                    server_name=config.name,
                ))
            return tools

        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        env_overrides: Optional[dict[str, str]] = None,
    ) -> dict:
        """
        Call a tool by spawning its server, sending the request, returning the result.

        env_overrides: extra env vars to inject (e.g. per-user tokens).
        These take precedence over the server config's env.
        """
        tool = self._tools.get(tool_name)
        if not tool:
            return {"error": f"Unknown tool: {tool_name}"}

        config = self._configs.get(tool.server_name)
        if not config:
            return {"error": f"No config for server: {tool.server_name}"}

        env = {**os.environ, **config.env, **(env_overrides or {})}
        proc = await asyncio.create_subprocess_exec(
            *config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )

        try:
            # Initialize
            await self._jsonrpc_call(proc, 1, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcpsubstrates", "version": "0.1.0"}
            })
            await self._jsonrpc_notify(proc, "notifications/initialized")

            # Call the tool
            result = await self._jsonrpc_call(proc, 2, "tools/call", {
                "name": tool_name,
                "arguments": arguments,
            }, timeout=CALL_TIMEOUT)

            return result.get("result", result)

        except Exception as e:
            logger.error(f"Tool call failed [{tool_name}]: {e}")
            return {"error": f"Tool call failed: {e}"}

        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()

    async def _jsonrpc_call(
        self,
        proc: asyncio.subprocess.Process,
        msg_id: int,
        method: str,
        params: dict,
        timeout: float = DISCOVERY_TIMEOUT,
    ) -> dict:
        """Send a JSON-RPC request and wait for the response."""
        msg = json.dumps({
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
            "params": params,
        })
        proc.stdin.write((msg + "\n").encode())
        await proc.stdin.drain()

        line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
        if not line:
            raise RuntimeError(f"Empty response for {method}")
        return json.loads(line.decode())

    async def _jsonrpc_notify(self, proc: asyncio.subprocess.Process, method: str):
        """Send a JSON-RPC notification (no response expected)."""
        msg = json.dumps({"jsonrpc": "2.0", "method": method})
        proc.stdin.write((msg + "\n").encode())
        await proc.stdin.drain()

    def get_all_tools(self) -> list[DiscoveredTool]:
        """Return all discovered tools."""
        return list(self._tools.values())

    def get_tools_for_servers(self, server_names: list[str]) -> list[DiscoveredTool]:
        """Return tools filtered to specific servers (for per-user enablement)."""
        tools = []
        for name in server_names:
            for tool_name in self._server_tools.get(name, []):
                if tool_name in self._tools:
                    tools.append(self._tools[tool_name])
        return tools

    def get_server_for_tool(self, tool_name: str) -> Optional[str]:
        """Return which server owns a tool."""
        tool = self._tools.get(tool_name)
        return tool.server_name if tool else None

    def get_tool_schema(self, tool_name: str) -> Optional[dict]:
        """Return the MCP tool schema for a specific tool."""
        tool = self._tools.get(tool_name)
        if not tool:
            return None
        return {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
        }

"""
MCP Server Backend Manager

Manages backend MCP servers — both local subprocesses (stdio JSON-RPC) and
remote HTTP backends (e.g. Argus on the tailnet).

Architecture:
  - Subprocess backends: spawn, JSON-RPC over stdio (existing pattern)
  - Remote backends: HTTP calls to a tool server (GET /tools, POST /call)
  - Discovery: get tool schemas from each backend, cache them
  - Execution: route tool calls to the appropriate backend
  - Agnostic: any backend that exposes the right interface works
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

import httpx

logger = logging.getLogger(__name__)

# How long to wait for a subprocess response during discovery
DISCOVERY_TIMEOUT = float(os.getenv("MCP_DISCOVERY_TIMEOUT", "10"))
# How long to wait for a tool call response
CALL_TIMEOUT = float(os.getenv("MCP_CALL_TIMEOUT", "30"))

# Bound an entire newline-delimited JSON-RPC message, including its envelope.
STDIO_FRAME_LIMIT = 2 * 1024 * 1024

# How long to wait for remote backend HTTP calls
REMOTE_TIMEOUT = float(os.getenv("MCP_REMOTE_TIMEOUT", "30"))


@dataclass
class ServerConfig:
    """Configuration for a backend MCP server."""
    name: str                   # unique identifier (e.g. "forgejo")
    display_name: str           # human-readable (e.g. "Forgejo")
    description: str
    tools_prefix: str           # e.g. "forgejo_"
    backend_type: str = "subprocess"  # "subprocess" or "remote"
    command: list[str] = field(default_factory=list)  # for subprocess backends
    url: str = ""               # for remote backends (e.g. "http://100.126.134.91:8765")
    env: dict[str, str] = field(default_factory=dict)  # extra env vars (subprocess only)
    enabled: bool = True
    auto_enable: bool = True    # auto-enable for new users?
    restricted: bool = False    # hide from dashboard unless operator enables for user?


@dataclass
class DiscoveredTool:
    """A tool discovered from a backend server."""
    name: str
    description: str
    input_schema: dict
    server_name: str            # which ServerConfig this came from


class SubprocessManager:
    """
    Manages backend MCP servers (subprocess and remote).

    Lifecycle:
      1. discover_all() — discover tools from each server, cache schemas
      2. get_tools(server_names) — return cached tool schemas
      3. call_tool(tool_name, arguments) — route call to the right backend
      4. rediscover_server(name) — re-discover a single server (e.g. after failure)
      5. start_rediscovery_loop() — background task retries failed remote backends
    """

    def __init__(self):
        self._configs: dict[str, ServerConfig] = {}
        self._tools: dict[str, DiscoveredTool] = {}  # tool_name -> DiscoveredTool
        self._server_tools: dict[str, list[str]] = {}  # server_name -> [tool_names]
        self._failed_remotes: set[str] = set()  # server names that failed discovery
        self._rediscovery_task: Optional[asyncio.Task] = None

    def register(self, config: ServerConfig):
        """Register a server config (does not start discovery)."""
        self._configs[config.name] = config
        if config.backend_type == "remote":
            logger.info(f"Registered remote backend: {config.name} ({config.url})")
        else:
            logger.info(f"Registered subprocess backend: {config.name} ({config.command})")

    async def discover_all(self) -> dict[str, list[DiscoveredTool]]:
        """
        Discover tools from all registered+enabled servers.
        Returns {server_name: [tools]}.
        """
        results = {}
        self._failed_remotes.clear()
        for name, config in self._configs.items():
            if not config.enabled:
                logger.info(f"Skipping disabled server: {name}")
                continue
            try:
                if config.backend_type == "remote":
                    tools = await self._discover_remote(config)
                else:
                    tools = await self._discover_subprocess(config)
                results[name] = tools
                self._server_tools[name] = [t.name for t in tools]
                for tool in tools:
                    self._tools[tool.name] = tool
                logger.info(f"Discovered {len(tools)} tools from {name} ({config.backend_type})")
            except Exception as e:
                logger.error(f"Discovery failed for {name}: {e}")
                results[name] = []
                if config.backend_type == "remote":
                    self._failed_remotes.add(name)

        if self._failed_remotes:
            logger.warning(
                f"Remote backends failed discovery (will retry): "
                f"{', '.join(sorted(self._failed_remotes))}"
            )

        return results

    async def rediscover_server(self, name: str) -> bool:
        """Re-discover tools from a single server.

        Useful for retrying after a transient failure or when a remote
        backend comes online after MCPSubstrates started. Returns True
        if discovery succeeded.
        """
        config = self._configs.get(name)
        if not config or not config.enabled:
            return False

        try:
            if config.backend_type == "remote":
                tools = await self._discover_remote(config)
            else:
                tools = await self._discover_subprocess(config)

            # Clear any previously cached tools for this server
            old_tool_names = self._server_tools.get(name, [])
            for old_name in old_tool_names:
                self._tools.pop(old_name, None)

            # Register new tools
            self._server_tools[name] = [t.name for t in tools]
            for tool in tools:
                self._tools[tool.name] = tool

            self._failed_remotes.discard(name)
            logger.info(f"Re-discovered {len(tools)} tools from {name}")
            return True

        except Exception as e:
            logger.error(f"Re-discovery failed for {name}: {e}")
            return False

    async def _rediscovery_loop(self):
        """Background loop that retries failed remote backends.

        Runs every 60 seconds. Once all failed remotes are recovered,
        the loop sleeps longer (5 min) as a health check. Stops when
        cancelled.
        """
        # Wait a bit before first retry — give backends time to start
        await asyncio.sleep(30)

        while True:
            if self._failed_remotes:
                # Retry failed remotes
                for name in list(self._failed_remotes):
                    logger.info(f"Retrying discovery for {name}...")
                    await self.rediscover_server(name)

                interval = 60  # retry every minute while failures exist
            else:
                interval = 300  # health check every 5 min when all healthy

            await asyncio.sleep(interval)

    def start_rediscovery_loop(self):
        """Start the background re-discovery task. Call once at startup."""
        if self._rediscovery_task is None or self._rediscovery_task.done():
            self._rediscovery_task = asyncio.create_task(self._rediscovery_loop())
            logger.info("Started remote backend re-discovery loop")

    def stop_rediscovery_loop(self):
        """Stop the background re-discovery task."""
        if self._rediscovery_task and not self._rediscovery_task.done():
            self._rediscovery_task.cancel()
            logger.info("Stopped remote backend re-discovery loop")

    async def _discover_remote(self, config: ServerConfig) -> list[DiscoveredTool]:
        """Discover tools from a remote HTTP backend.

        Raises on failure so discover_all() logs it and continues with
        other servers — a single unreachable backend shouldn't block startup.
        """
        url = config.url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=REMOTE_TIMEOUT) as client:
                resp = await client.get(f"{url}/tools")
                resp.raise_for_status()
                data = resp.json()
        except httpx.ConnectError:
            raise RuntimeError(
                f"Remote backend {config.name} unreachable at {config.url}. "
                f"Is the server running? Is the tailnet route up?"
            )
        except httpx.TimeoutException:
            raise RuntimeError(
                f"Remote backend {config.name} timed out during discovery ({config.url})"
            )
        except httpx.HTTPStatusError as e:
            raise RuntimeError(
                f"Remote backend {config.name} returned {e.response.status_code} "
                f"during discovery: {e.response.text[:200]}"
            )

        raw_tools = data.get("tools", [])
        tools = []
        for t in raw_tools:
            tools.append(DiscoveredTool(
                name=t["name"],
                description=t.get("description", ""),
                input_schema=t.get("inputSchema", {}),
                server_name=config.name,
            ))
        return tools

    async def _discover_subprocess(self, config: ServerConfig) -> list[DiscoveredTool]:
        """Spawn a server, discover its tools, shut it down."""
        env = {**os.environ, **config.env}
        proc = await asyncio.create_subprocess_exec(
            *config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            limit=STDIO_FRAME_LIMIT,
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
                await proc.communicate()

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        env_overrides: Optional[dict[str, str]] = None,
    ) -> dict:
        """
        Call a tool by routing to its backend (subprocess or remote).

        env_overrides: extra env vars to inject (e.g. per-user tokens).
        These take precedence over the server config's env. Only used
        for subprocess backends — remote backends handle their own config.
        """
        tool = self._tools.get(tool_name)
        if not tool:
            return {"error": f"Unknown tool: {tool_name}"}

        config = self._configs.get(tool.server_name)
        if not config:
            return {"error": f"No config for server: {tool.server_name}"}

        if config.backend_type == "remote":
            return await self._call_remote(config, tool_name, arguments)
        else:
            return await self._call_subprocess(config, tool_name, arguments, env_overrides)

    async def _call_remote(
        self,
        config: ServerConfig,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict:
        """Call a tool on a remote HTTP backend.

        Returns MCP-shaped result dict. Errors are returned as structured
        content so the calling model gets actionable context, not just
        a generic failure string.
        """
        url = config.url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=REMOTE_TIMEOUT) as client:
                resp = await client.post(
                    f"{url}/call",
                    json={"name": tool_name, "arguments": arguments},
                )

            # Backend returned an HTTP error — try to extract its error message
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                    detail = body.get("error", body.get("detail", resp.text[:500]))
                except Exception:
                    detail = resp.text[:500]
                logger.error(f"Remote backend error [{tool_name}] {resp.status_code}: {detail}")
                return {
                    "content": [{"type": "text", "text": (
                        f"Error from {config.display_name} ({resp.status_code}): {detail}"
                    )}],
                    "isError": True,
                }

            result = resp.json()

            # If the backend itself signals an error in its response body
            if result.get("isError") or (isinstance(result.get("error"), str)):
                err_msg = result.get("error") or "Unknown error from backend"
                # Wrap in content array if not already
                if "content" not in result:
                    result = {
                        "content": [{"type": "text", "text": f"Error from {config.display_name}: {err_msg}"}],
                        "isError": True,
                    }
                return result

            return result

        except httpx.TimeoutException:
            logger.error(f"Remote call timed out [{tool_name}] -> {config.url}")
            return {
                "content": [{"type": "text", "text": (
                    f"{config.display_name} timed out after {REMOTE_TIMEOUT}s. "
                    f"The remote backend at {config.url} did not respond in time. "
                    f"This may indicate the host is under load or unreachable."
                )}],
                "isError": True,
            }
        except httpx.ConnectError as e:
            logger.error(f"Remote backend unreachable [{tool_name}] -> {config.url}: {e}")
            return {
                "content": [{"type": "text", "text": (
                    f"{config.display_name} is unreachable at {config.url}. "
                    f"Connection refused or host not found. "
                    f"Verify the backend is running and the tailnet route is up."
                )}],
                "isError": True,
            }
        except Exception as e:
            logger.error(f"Remote call failed [{tool_name}]: {e}")
            return {
                "content": [{"type": "text", "text": (
                    f"{config.display_name} remote call failed: {type(e).__name__}: {e}"
                )}],
                "isError": True,
            }

    async def _call_subprocess(
        self,
        config: ServerConfig,
        tool_name: str,
        arguments: dict[str, Any],
        env_overrides: Optional[dict[str, str]] = None,
    ) -> dict:
        """Call a tool by spawning its subprocess backend."""
        env = {**os.environ, **config.env, **(env_overrides or {})}
        proc = await asyncio.create_subprocess_exec(
            *config.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            limit=STDIO_FRAME_LIMIT,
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
                await proc.communicate()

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

        try:
            line = await asyncio.wait_for(proc.stdout.readuntil(b"\n"), timeout=timeout)
        except asyncio.LimitOverrunError as exc:
            raise RuntimeError(
                f"Subprocess response for {method} exceeds the {STDIO_FRAME_LIMIT}-byte MCP frame limit"
            ) from exc
        except asyncio.IncompleteReadError as exc:
            detail = "Incomplete" if exc.partial else "Empty"
            raise RuntimeError(f"{detail} subprocess response for {method}") from exc
        except asyncio.TimeoutError as exc:
            raise RuntimeError(f"Timed out waiting {timeout:g}s for subprocess response to {method}") from exc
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

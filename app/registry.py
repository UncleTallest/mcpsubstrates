"""
MCP Server Registry Management

Loads server configs from servers.json, syncs them to the DB for per-user
enablement tracking, and bridges the SubprocessManager for tool discovery.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from .database import MCPServer, UserServer, UserServerToken, User
from .subprocess_manager import SubprocessManager, ServerConfig

logger = logging.getLogger(__name__)

# Singleton subprocess manager — initialized at startup
_manager: Optional[SubprocessManager] = None


def get_manager() -> SubprocessManager:
    """Get the global subprocess manager."""
    if _manager is None:
        raise RuntimeError("SubprocessManager not initialized — call load_servers() first")
    return _manager


def load_servers_config(config_path: Optional[str] = None) -> list[dict]:
    """Load server definitions from servers.json."""
    if config_path is None:
        config_path = os.getenv(
            "MCP_SERVERS_CONFIG",
            str(Path(__file__).parent.parent / "servers.json")
        )

    path = Path(config_path)
    if not path.exists():
        logger.warning(f"servers.json not found at {path}")
        return []

    with open(path) as f:
        data = json.load(f)

    base_path = Path(path.parent / data.get("servers_base_path", ".")).resolve()
    servers = []
    for entry in data.get("servers", []):
        entry["_base_path"] = str(base_path)
        servers.append(entry)

    return servers


def load_servers(db: Session, config_path: Optional[str] = None) -> SubprocessManager:
    """
    Load servers from config, sync to DB, register with SubprocessManager.
    Called once at startup.
    """
    global _manager
    _manager = SubprocessManager()

    configs = load_servers_config(config_path)

    for entry in configs:
        name = entry["name"]
        base_path = entry.get("_base_path", ".")
        script = entry.get("script", "")
        full_script = str(Path(base_path) / script) if script else ""

        # Token policy fields
        token_policy = entry.get("token_policy", "shared")
        token_env_keys = ",".join(entry.get("token_env_keys", []))

        # Sync to DB (upsert)
        db_server = db.query(MCPServer).filter(MCPServer.name == name).first()
        if not db_server:
            db_server = MCPServer(
                name=name,
                display_name=entry.get("display_name", name),
                description=entry.get("description", ""),
                endpoint=full_script,  # store script path as endpoint
                tools_prefix=entry.get("tools_prefix", f"{name}_"),
                enabled=entry.get("enabled", True),
                token_policy=token_policy,
                token_env_keys=token_env_keys,
            )
            db.add(db_server)
            logger.info(f"Registered new server in DB: {name}")
        else:
            # Update from config (config is source of truth for metadata)
            db_server.display_name = entry.get("display_name", db_server.display_name)
            db_server.description = entry.get("description", db_server.description)
            db_server.endpoint = full_script
            db_server.tools_prefix = entry.get("tools_prefix", db_server.tools_prefix)
            db_server.enabled = entry.get("enabled", db_server.enabled)
            db_server.token_policy = token_policy
            db_server.token_env_keys = token_env_keys

        db.commit()

        # Build command: explicit "command" array (language-agnostic)
        # or "script" shorthand (Python, spawned with sys.executable)
        if "command" in entry:
            raw_cmd = entry["command"]
            # Resolve relative paths in the command against base_path
            resolved_cmd = []
            for i, part in enumerate(raw_cmd):
                if i > 0 and not part.startswith("/") and not part.startswith("-"):
                    candidate = Path(base_path) / part
                    if candidate.exists():
                        resolved_cmd.append(str(candidate))
                    else:
                        resolved_cmd.append(part)
                else:
                    resolved_cmd.append(part)
            spawn_command = resolved_cmd
        elif full_script:
            spawn_command = [sys.executable, full_script]
        else:
            spawn_command = None

        # Register with subprocess manager
        if entry.get("enabled", True) and spawn_command:
            _manager.register(ServerConfig(
                name=name,
                display_name=entry.get("display_name", name),
                description=entry.get("description", ""),
                command=spawn_command,
                tools_prefix=entry.get("tools_prefix", f"{name}_"),
                env=entry.get("env", {}),
                enabled=True,
            ))

    return _manager


def get_enabled_servers(db: Session, user: User) -> list[MCPServer]:
    """Get all enabled servers for a user."""
    user_servers = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.enabled == True
    ).all()
    return [us.server for us in user_servers if us.server.enabled]


def get_enabled_server_names(db: Session, user: User) -> list[str]:
    """Get names of enabled servers for a user."""
    servers = get_enabled_servers(db, user)
    if servers:
        return [s.name for s in servers]
    # If user has no explicit enablements, return all enabled servers
    # (new users get everything by default)
    all_enabled = db.query(MCPServer).filter(MCPServer.enabled == True).all()
    return [s.name for s in all_enabled]


def enable_server_for_user(db: Session, user: User, server_name: str):
    """Enable a server for a user."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return

    user_server = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.server_id == server.id
    ).first()

    if user_server:
        user_server.enabled = True
    else:
        user_server = UserServer(
            user_id=user.id,
            server_id=server.id,
            enabled=True,
        )
        db.add(user_server)
    db.commit()


def disable_server_for_user(db: Session, user: User, server_name: str):
    """Disable a server for a user."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return

    user_server = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.server_id == server.id
    ).first()

    if user_server:
        user_server.enabled = False
        db.commit()


def set_user_token(db: Session, user: User, server_name: str, env_key: str, env_value: str):
    """Set (upsert) a per-user token for a server."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        raise ValueError(f"Unknown server: {server_name}")
    if server.token_policy != "user_provided":
        raise ValueError(f"Server '{server_name}' uses shared tokens — users cannot set their own")

    # Validate the key is expected
    allowed_keys = [k.strip() for k in (server.token_env_keys or "").split(",") if k.strip()]
    if env_key not in allowed_keys:
        raise ValueError(f"'{env_key}' is not a valid token key for {server_name}. Expected: {allowed_keys}")

    token = db.query(UserServerToken).filter(
        UserServerToken.user_id == user.id,
        UserServerToken.server_id == server.id,
        UserServerToken.env_key == env_key,
    ).first()

    if token:
        token.env_value = env_value
    else:
        token = UserServerToken(
            user_id=user.id,
            server_id=server.id,
            env_key=env_key,
            env_value=env_value,
        )
        db.add(token)
    db.commit()


def delete_user_tokens(db: Session, user: User, server_name: str):
    """Delete all per-user tokens for a server."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        raise ValueError(f"Unknown server: {server_name}")

    db.query(UserServerToken).filter(
        UserServerToken.user_id == user.id,
        UserServerToken.server_id == server.id,
    ).delete()
    db.commit()


def get_user_tokens(db: Session, user: User, server_name: str) -> dict[str, str]:
    """Get per-user tokens for a server as {env_key: env_value}."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return {}

    tokens = db.query(UserServerToken).filter(
        UserServerToken.user_id == user.id,
        UserServerToken.server_id == server.id,
    ).all()
    return {t.env_key: t.env_value for t in tokens}


def get_server_info(db: Session, server_name: str) -> Optional[dict]:
    """Get server info including token policy."""
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return None
    return {
        "name": server.name,
        "display_name": server.display_name,
        "description": server.description,
        "enabled": server.enabled,
        "token_policy": server.token_policy,
        "token_env_keys": [k.strip() for k in (server.token_env_keys or "").split(",") if k.strip()],
    }

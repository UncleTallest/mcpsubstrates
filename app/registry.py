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

from .database import MCPServer, UserServer, UserServerToken, User, encrypt_token, decrypt_token
from .google_grants import find_google_token, verified_scopes
from .google_scopes import FEATURE_SCOPES
from .subprocess_manager import DiscoveredTool, SubprocessManager, ServerConfig

logger = logging.getLogger(__name__)

# Singleton subprocess manager — initialized at startup
_manager: Optional[SubprocessManager] = None

# Server metadata not in DB (e.g. oauth_provider from servers.json)
_server_extra: dict[str, dict] = {}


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

        # Store extra metadata not in DB
        backend_type = entry.get("backend_type", "subprocess")
        auto_enable = entry.get("auto_enable", True)
        restricted = entry.get("restricted", False)

        extra = {"require_account": True} if entry.get("require_account") else {}
        if entry.get("oauth_provider"):
            extra["oauth_provider"] = entry["oauth_provider"]
        if auto_enable is False:
            extra["auto_enable"] = False
        if restricted:
            extra["restricted"] = True
        if extra:
            _server_extra[name] = extra
        else:
            _server_extra.pop(name, None)

        if backend_type == "remote":
            # Remote backend — register with URL, no command
            remote_url = entry.get("url", "")
            if entry.get("enabled", True) and remote_url:
                _manager.register(ServerConfig(
                    name=name,
                    display_name=entry.get("display_name", name),
                    description=entry.get("description", ""),
                    tools_prefix=entry.get("tools_prefix", f"{name}_"),
                    backend_type="remote",
                    url=remote_url,
                    enabled=True,
                    auto_enable=auto_enable,
                    restricted=restricted,
                ))
        else:
            # Subprocess backend — build command: explicit "command" array
            # (language-agnostic) or "script" shorthand (Python, spawned
            # with sys.executable)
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
                    tools_prefix=entry.get("tools_prefix", f"{name}_"),
                    backend_type="subprocess",
                    command=spawn_command,
                    env=entry.get("env", {}),
                    enabled=True,
                    auto_enable=auto_enable,
                    restricted=restricted,
                ))

    return _manager


PUBLIC_SERVERS = frozenset({"iris", "github"})

# Iris tools that write to Google Calendar; each needs the account's separate event-write consent.
CALENDAR_WRITE_TOOLS = frozenset({
    "iris_calendar_create_event", "iris_calendar_update_event", "iris_calendar_delete_event",
})


def can_access_server(server_name: str, user: User | None = None) -> bool:
    if server_name in PUBLIC_SERVERS:
        return True
    if user is None:
        return False
    if user.is_admin:
        return True
    trusted = {email.strip().casefold() for email in
               os.getenv("MCP_TRUSTED_PILOT_EMAILS", "").split(",") if email.strip()}
    return user.email.casefold() in trusted


def get_enabled_servers(db: Session, user: User) -> list[MCPServer]:
    """Get all enabled servers for a user."""
    user_servers = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.enabled == True
    ).all()
    return [us.server for us in user_servers if us.server.enabled and can_access_server(us.server.name, user)]


def get_enabled_server_names(db: Session, user: User) -> list[str]:
    """Get names of enabled servers for a user."""
    servers = get_enabled_servers(db, user)
    if servers:
        return [s.name for s in servers]
    # If user has no explicit enablements, return all enabled servers
    # EXCEPT restricted ones (those require explicit operator enablement)
    all_enabled = db.query(MCPServer).filter(MCPServer.enabled == True).all()
    return [
        s.name for s in all_enabled
        if can_access_server(s.name, user) and _server_extra.get(s.name, {}).get("restricted") is not True
    ]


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


def set_user_token(db: Session, user: User, server_name: str, env_key: str, env_value: str,
                   account_label: str | None = None):
    """Set (upsert) a per-user token for a server.

    account_label: for multi-account servers (e.g. iris), identifies which
    external account this token belongs to (e.g. Gmail address). None for
    single-account servers.
    """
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
        UserServerToken.account_label == account_label,
    ).first()

    encrypted_value = encrypt_token(env_value)
    if token:
        token.env_value = encrypted_value
    else:
        token = UserServerToken(
            user_id=user.id,
            server_id=server.id,
            env_key=env_key,
            env_value=encrypted_value,
            account_label=account_label,
        )
        db.add(token)
    db.commit()


def delete_user_tokens(db: Session, user: User, server_name: str,
                       account_label: str | None = None):
    """Delete per-user tokens for a server.

    If account_label is given, delete only that account's tokens.
    If None, delete all tokens (all accounts) for backward compat.
    """
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        raise ValueError(f"Unknown server: {server_name}")

    q = db.query(UserServerToken).filter(
        UserServerToken.user_id == user.id,
        UserServerToken.server_id == server.id,
    )
    if account_label is not None:
        q = q.filter(UserServerToken.account_label == account_label)
    q.delete()
    db.commit()


def get_user_tokens(db: Session, user: User, server_name: str,
                    account_label: str | None = None) -> dict[str, str]:
    """Get per-user tokens for a server as {env_key: env_value}.

    If account_label is given, return only that account's tokens.
    If None, return the first account's tokens (backward compat for
    single-account callers) or tokens with no account_label.
    """
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return {}

    if account_label is not None:
        tokens = db.query(UserServerToken).filter(
            UserServerToken.user_id == user.id,
            UserServerToken.server_id == server.id,
            UserServerToken.account_label == account_label,
        ).all()
    else:
        # Backward compat: try tokens with no label first, then fall back to first account
        tokens = db.query(UserServerToken).filter(
            UserServerToken.user_id == user.id,
            UserServerToken.server_id == server.id,
            UserServerToken.account_label == None,
        ).all()
        if not tokens:
            # Return the first account's tokens (oldest by created_at)
            first = db.query(UserServerToken).filter(
                UserServerToken.user_id == user.id,
                UserServerToken.server_id == server.id,
            ).order_by(UserServerToken.created_at).first()
            if first and first.account_label:
                tokens = db.query(UserServerToken).filter(
                    UserServerToken.user_id == user.id,
                    UserServerToken.server_id == server.id,
                    UserServerToken.account_label == first.account_label,
                ).all()

    result = {}
    for t in tokens:
        try:
            result[t.env_key] = decrypt_token(t.env_value)
        except Exception:
            # Fallback: treat as plaintext (should not happen after migration)
            logger.warning(f"Token decryption failed for key {t.env_key} (id={t.id}) — returning raw value")
            result[t.env_key] = t.env_value
    return result


def get_user_accounts(db: Session, user: User, server_name: str) -> list[str]:
    """Get list of connected account labels for a server.

    Returns list of account_label strings (e.g. Gmail addresses for iris).
    Excludes tokens with no account_label (legacy single-account).
    """
    server = db.query(MCPServer).filter(MCPServer.name == server_name).first()
    if not server:
        return []

    tokens = db.query(UserServerToken.account_label).filter(
        UserServerToken.user_id == user.id,
        UserServerToken.server_id == server.id,
        UserServerToken.account_label != None,
    ).order_by(UserServerToken.created_at).distinct().all()
    return [t[0] for t in tokens]


def tool_input_schema(tool: DiscoveredTool) -> dict:
    """Publish the hub's account requirement even if the backend omits it."""
    schema = tool.input_schema or {}
    if not get_server_extra(tool.server_name).get("require_account"):
        return schema

    properties = dict(schema.get("properties", {}))
    properties["account"] = {
        "type": "string",
        "description": "Connected account email or an unambiguous local part followed by @ (e.g. work@).",
    }
    return {
        **schema,
        "type": "object",
        "properties": properties,
        "required": list(dict.fromkeys([*schema.get("required", []), "account"])),
    }


def resolve_tool_tokens(db: Session, user: User, server: MCPServer, tool_name: str,
                        arguments: dict) -> dict[str, str]:
    """Consume the hub's account selector and obtain credentials for this call."""
    selector = arguments.pop("account", None)
    if isinstance(selector, str):
        selector = selector.strip() or None

    requires_account = get_server_extra(server.name).get("require_account")
    if not requires_account:
        # Honor the schema marker used by older configurations.
        requires_account = any(
            tool.name == tool_name and "account" in ((tool.input_schema or {}).get("properties") or {})
            for tool in get_manager().get_tools_for_servers([server.name])
        )

    if requires_account:
        accounts = get_user_accounts(db, user, server.name)
        choices = (
            f"Connected accounts: {', '.join(accounts)}. Pass the intended email or a unique local part followed by @."
            if accounts else f"No {server.name} accounts are connected. Connect one at /dashboard."
        )
        if selector is None:
            raise ValueError(f"Missing 'account' for {tool_name}. {choices}")
        if not isinstance(selector, str):
            raise ValueError(f"'account' must be a string. {choices}")

        value = selector.casefold()
        if value.endswith("@") and value.count("@") == 1 and len(value) > 1:
            matches = [
                label for label in accounts
                if "@" in label and label.rsplit("@", 1)[0].casefold() == value[:-1]
            ]
        else:
            matches = [label for label in accounts if label.casefold() == value]

        if not matches:
            raise ValueError(f"Unknown account selector for {tool_name}. {choices}")
        if len(matches) > 1:
            raise ValueError(f"Ambiguous account selector for {tool_name}. Matching accounts: {', '.join(matches)}.")
        selector = matches[0]

    tokens = get_user_tokens(db, user, server.name, account_label=selector)
    required = [key.strip() for key in (server.token_env_keys or "").split(",") if key.strip()]
    missing = [key for key in required if not tokens.get(key)]
    if missing:
        account = f" for account {selector}" if requires_account else ""
        raise ValueError(f"Missing required tokens for {server.name}{account}: {', '.join(missing)}. See /dashboard.")
    if server.name == "iris" and tool_name in CALENDAR_WRITE_TOOLS:
        token = find_google_token(db, user.id, selector) if selector else None
        if not FEATURE_SCOPES["calendar_owned_write"].issubset(verified_scopes(db, token)):
            raise ValueError(f"Changing calendar events requires separate consent for {selector}. "
                             "Use Connect Calendar event creation on the dashboard.")
    return tokens


def get_server_extra(server_name: str) -> dict:
    """Get extra metadata for a server (e.g. oauth_provider)."""
    return _server_extra.get(server_name, {})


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

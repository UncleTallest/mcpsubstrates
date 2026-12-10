"""New shared files: when Iris creates something for one account, queue it for the login's other limited accounts.

Under drive.file, a file Iris creates is open to the account that created it and to nobody else's Iris connection,
even when it sits in a folder all of them can see. Tam's household runs several Google accounts under one hub login
and the corvids share working files, so each new file has to be chosen once on every other account.

The hub already relays every Iris call. After a successful create, this adds the new item's ID to the prepared list
(`PreparedDriveSet`) of each *other* account under the same login that is on limited Drive access. The dashboard's
existing "Choose prepared files" button then offers it in Google's picker, 100 at a time. Nothing here may ever break
a tool call: failures are logged and swallowed.
"""
import json
import logging
import re
from datetime import datetime

from sqlalchemy.orm import Session

from .database import PreparedDriveSet, User
from .google_grants import find_google_token, verified_scopes
from .limited_drive import is_limited
from .registry import get_user_accounts

logger = logging.getLogger(__name__)

ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")

# Iris tools that create a Drive item, and how to tell from their JSON result that something new was made.
_CREATORS = {
    "iris_drive_write": lambda r: r.get("fileId") if r.get("created") is True else None,
    "iris_drive_create_folder": lambda r: r.get("folderId") if r.get("created") else None,
    "iris_docs_create": lambda r: r.get("documentId"),
    "iris_sheets_create": lambda r: r.get("spreadsheetId"),
}


def created_item(tool_name: str, result: dict) -> str | None:
    """The ID of the item a successful create call made, or None."""
    pick = _CREATORS.get(tool_name)
    if pick is None or not isinstance(result, dict) or "error" in result:
        return None
    for item in result.get("content") or []:
        if not (isinstance(item, dict) and item.get("type") == "text"):
            continue
        try:
            data = json.loads(item.get("text") or "")
        except ValueError:
            continue
        if isinstance(data, dict):
            item_id = pick(data)
            if isinstance(item_id, str) and ID_RE.match(item_id):
                return item_id
    return None


def _matching_account(accounts: list[str], selector) -> str | None:
    """Same rules as the hub's account selector: full email, or a unique local part followed by @."""
    if not isinstance(selector, str) or not selector.strip():
        return None
    value = selector.strip().casefold()
    if value.endswith("@") and value.count("@") == 1 and len(value) > 1:
        matches = [a for a in accounts if "@" in a and a.rsplit("@", 1)[0].casefold() == value[:-1]]
    else:
        matches = [a for a in accounts if a.casefold() == value]
    return matches[0] if len(matches) == 1 else None


def queue_for_siblings(db: Session, user: User, creator: str, item_id: str) -> list[str]:
    """Add item_id to the prepared list of every other limited account of this login. Returns those accounts."""
    queued = []
    for account in get_user_accounts(db, user, "iris"):
        if account.casefold() == creator.casefold():
            continue
        if not is_limited(verified_scopes(db, find_google_token(db, user.id, account))):
            continue          # full-Drive accounts can already open it
        row = db.query(PreparedDriveSet).filter_by(user_id=user.id, account=account.casefold()).one_or_none()
        if row is None:
            row = PreparedDriveSet(user_id=user.id, account=account.casefold(), source_account=creator,
                                   roots="[]", item_ids="[]", pending_ids="[]",
                                   built_at=datetime.utcnow())
            db.add(row)
        items = json.loads(row.item_ids or "[]")
        if item_id not in items:
            items.append(item_id)
            row.item_ids = json.dumps(items)
        if row.pending_ids is not None:            # unchecked lists pick it up on their first check
            pending = json.loads(row.pending_ids)
            if item_id not in pending:
                pending.append(item_id)
                row.pending_ids = json.dumps(pending)
        queued.append(account)
    if queued:
        db.commit()
    return queued


def note_created(db: Session, user: User, tool_name: str, arguments: dict, result: dict) -> None:
    """Hook for both MCP transports, called after an Iris tool returns. Never raises."""
    try:
        item_id = created_item(tool_name, result)
        if not item_id:
            return
        creator = _matching_account(get_user_accounts(db, user, "iris"), (arguments or {}).get("account"))
        if not creator:
            return
        queued = queue_for_siblings(db, user, creator, item_id)
        if queued:
            logger.info("shared files: %s from %s queued for %d other account(s)", tool_name, creator, len(queued))
    except Exception:                                      # noqa: BLE001 -- must never break the tool call
        db.rollback()
        logger.exception("shared files: could not queue a new item")

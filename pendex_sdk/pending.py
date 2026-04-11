"""Persistent pending items tracker.

Stores item IDs created by this SDK instance to ~/.pendex/pending_items.json
so they can be recovered after client restarts (Claude Code, Cursor, etc.).

Items are added when created via create() or create_and_wait().
Items are removed when they reach a terminal status (resolved, dismissed, auto_resolved).
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

DISPATCH_DIR = Path.home() / ".pendex"
PENDING_FILE = DISPATCH_DIR / "pending_items.json"


def _read_pending() -> list[dict]:
    if not PENDING_FILE.exists():
        return []
    try:
        return json.loads(PENDING_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def _write_pending(items: list[dict]):
    DISPATCH_DIR.mkdir(parents=True, exist_ok=True)
    PENDING_FILE.write_text(json.dumps(items, indent=2))
    try:
        os.chmod(PENDING_FILE, 0o600)
    except (OSError, NotImplementedError):
        pass


def add_pending(item_id: str, item_type: str, title: str, agent_name: str = ""):
    items = _read_pending()
    # Don't duplicate
    if any(i["item_id"] == item_id for i in items):
        return
    items.append({
        "item_id": item_id,
        "type": item_type,
        "title": title,
        "agent_name": agent_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    _write_pending(items)


def remove_pending(item_id: str):
    items = _read_pending()
    items = [i for i in items if i["item_id"] != item_id]
    _write_pending(items)


def list_pending() -> list[dict]:
    return _read_pending()


def clear_pending():
    _write_pending([])

"""Pngr MCP Server — lets any MCP client (Claude Code, Cursor, etc.) create action items.

Tools:
  - pngr_create: Create an action item in the queue
  - pngr_create_and_wait: Create an item and wait for human response
  - pngr_get: Get an item's current status
  - pngr_list: List items in the queue
  - pngr_resolve: Auto-resolve an item

Usage:
  As a stdio MCP server (add to Claude Code config):
    {
      "mcpServers": {
        "pngr": {
          "command": "python",
          "args": ["-m", "pngr_sdk.mcp_server"],
          "env": {
            "PNGR_API_KEY": "dk_...",
            "PNGR_BASE_URL": "http://localhost:8000"
          }
        }
      }
    }
"""

import asyncio
import json
import os
import sys
from typing import Any

# MCP protocol constants
JSONRPC_VERSION = "2.0"

# Config from environment (all optional — auto-discovers from ~/.pngr/)
API_KEY = os.environ.get("PNGR_API_KEY", "")
BASE_URL = os.environ.get("PNGR_BASE_URL", "")

# Cached client
_client_cache = None


def _get_base_url() -> str:
    """Get the Pngr server URL from env or stored credentials."""
    if BASE_URL:
        return BASE_URL
    from pngr_sdk.auth import get_stored_credentials
    creds = get_stored_credentials()
    if creds and creds.get("base_url"):
        return creds["base_url"]
    return "http://localhost:8000"


def _get_client():
    """Get or create a Pngr client. Auto-discovers credentials and agent.

    Priority:
    1. PNGR_API_KEY env var (explicit agent key)
    2. User token from `pngr login` (multi-agent mode)

    Token-based clients are re-created when the token changes (e.g. after auto-refresh).
    """
    from pngr_sdk.client import Pngr

    global _client_cache

    base_url = _get_base_url()

    # Option 1: Explicit API key from env (single-agent mode) — cache forever
    if API_KEY:
        if not _client_cache:
            _client_cache = Pngr(api_key=API_KEY, base_url=base_url)
        return _client_cache

    # Option 2: User token (multi-agent mode) — re-fetch token each call
    # so auto-refresh kicks in when the old token expires
    from pngr_sdk.auth import get_stored_token
    token = get_stored_token()
    if not token:
        raise RuntimeError(
            "Not authenticated. Run: pngr login --url <server-url>"
        )

    # Rebuild client if token changed (refreshed) or first call
    if not _client_cache or _client_cache._headers.get("Authorization") != f"Bearer {token}":
        _client_cache = Pngr(token=token, base_url=base_url)

    return _client_cache


def _load_cached_agent_key() -> str | None:
    """Load cached agent API key from ~/.pngr/agent.json"""
    from pathlib import Path
    agent_file = Path.home() / ".pngr" / "agent.json"
    if not agent_file.exists():
        return None
    try:
        data = json.loads(agent_file.read_text())
        return data.get("api_key")
    except (json.JSONDecodeError, OSError):
        return None


def _clear_cached_agent_key():
    """Remove cached agent key (e.g. when it's invalid)."""
    from pathlib import Path
    agent_file = Path.home() / ".pngr" / "agent.json"
    if agent_file.exists():
        agent_file.unlink()


def _save_cached_agent_key(api_key: str, agent_id: str):
    """Save agent API key to ~/.pngr/agent.json for reuse across sessions."""
    from pathlib import Path
    agent_file = Path.home() / ".pngr" / "agent.json"
    agent_file.parent.mkdir(parents=True, exist_ok=True)
    agent_file.write_text(json.dumps({
        "api_key": api_key,
        "agent_id": agent_id,
        "base_url": _get_base_url(),
    }, indent=2))
    try:
        import os
        os.chmod(agent_file, 0o600)
    except (OSError, NotImplementedError):
        pass


TOOLS = [
    {
        "name": "pngr_create",
        "description": (
            "FIRE-AND-FORGET NOTIFICATION. Creates an item in the Pngr inbox without waiting for a response. "
            "IMPORTANT CONTRACT: by default the user CANNOT act on this item — the inbox hides action buttons "
            "and the response input form, because there is no path back to you. Only `Dismiss` is shown so the "
            "user can clear it from their inbox. Use this strictly for one-way alerts (build finished, "
            "deploy succeeded, error reported) where you don't need an answer.\n\n"
            "If you do need a response, use `pngr_create_and_wait` instead — it blocks until the user "
            "responds and returns their answer. Use `pngr_create` (this tool) ONLY when you genuinely don't "
            "need a reply.\n\n"
            "Advanced: set `expects_response=true` only if your runtime will later call `pngr_check_pending` "
            "to discover the user's response, or your agent has a registered callback_url webhook. Setting "
            "this flag without a pickup mechanism will lure the user into responding to nothing — don't do it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["approval", "question", "error", "completion", "review"],
                    "description": "The type of action item",
                },
                "title": {
                    "type": "string",
                    "description": "Short summary of what needs attention (max 200 chars)",
                },
                "body": {
                    "type": "string",
                    "description": "Detailed description, context, or content for the human to review",
                },
                "actions": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {"type": "string"},
                            {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string", "description": "Action identifier"},
                                    "label": {"type": "string", "description": "Button label shown to user"},
                                    "style": {"type": "string", "enum": ["primary", "danger", "default"]},
                                    "input": {
                                        "type": "object",
                                        "description": "If set, clicking this action shows an editable text area before submitting",
                                        "properties": {
                                            "type": {"type": "string", "enum": ["textarea", "text"]},
                                            "prefill": {"type": "string", "description": "Pre-filled text for the user to edit"},
                                            "placeholder": {"type": "string"},
                                            "label": {"type": "string", "description": "Label shown above the input"},
                                        },
                                    },
                                },
                                "required": ["id", "label"],
                            },
                        ],
                    },
                    "description": "Available actions. Simple strings like 'approve' or objects with input forms: {id, label, style?, input?: {type, prefill?, placeholder?}}. Use input.prefill to give the user a draft message they can edit before sending.",
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                    "description": "Priority level. Use 'critical' sparingly.",
                    "default": "medium",
                },
                "context": {
                    "type": "object",
                    "description": "Optional structured metadata (model used, cost, tokens, etc.)",
                },
                "topic": {
                    "type": "string",
                    "description": "Topic/thread name. Items with the same agent + topic form a conversation thread.",
                },
                "agent_id": {
                    "type": "string",
                    "description": "Agent ID to send as. Use pngr_list_agents to see available agents. If omitted, uses the default agent.",
                },
                "expects_response": {
                    "type": "boolean",
                    "description": (
                        "Set to true ONLY if your runtime will pick up the user's response via "
                        "`pngr_check_pending` later, or the agent has a callback_url webhook. "
                        "Default false — the inbox will hide action buttons and the input box for "
                        "this item, since clicking them would deliver to nobody."
                    ),
                    "default": False,
                },
            },
            "required": ["type", "title", "actions"],
        },
    },
    {
        "name": "pngr_list_agents",
        "description": "List all agents you own. Returns agent IDs, names, emojis, and colors. Use this to find the right agent_id when creating items.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "pngr_create_and_wait",
        "description": (
            "BLOCKING REQUEST FOR A RESPONSE. Creates an item in the Pngr inbox, polls until the user "
            "responds, and returns their action + message. The inbox shows full action buttons + a response "
            "textarea, because there's a real listener (you) waiting on the other end.\n\n"
            "Use this whenever you need the user's answer to continue — approval, a typed reply, a yes/no. "
            "If you don't actually need a response, use `pngr_create` instead (fire-and-forget; the inbox "
            "will hide interactive controls)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["approval", "question", "error", "completion", "review"],
                },
                "title": {"type": "string"},
                "body": {"type": "string"},
                "actions": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                    "default": "medium",
                },
                "context": {"type": "object"},
                "timeout_seconds": {
                    "type": "integer",
                    "description": "Max seconds to wait for response (default: 300)",
                    "default": 300,
                },
            },
            "required": ["type", "title", "actions"],
        },
    },
    {
        "name": "pngr_get",
        "description": "Get the current status of an action item by ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "The item UUID"},
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "pngr_list",
        "description": "List action items in the queue. Useful for checking what's pending.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "snoozed", "responded", "resolved", "dismissed"],
                    "description": "Filter by status (default: all)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max items to return (default: 20)",
                    "default": 20,
                },
            },
        },
    },
    {
        "name": "pngr_update",
        "description": "Update an existing item's title, body, actions, or priority. Use this to post a status message (e.g. 'Looking into it...') and then replace it with the real content. Use pngr_get first to read the current message.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "The item UUID to update"},
                "title": {"type": "string", "description": "New title (replaces existing)"},
                "body": {"type": "string", "description": "New body (replaces existing). Use append_body instead to add to existing."},
                "append_body": {"type": "string", "description": "Text to append to existing body"},
                "actions": {
                    "type": "array",
                    "items": {
                        "oneOf": [
                            {"type": "string"},
                            {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string"},
                                    "label": {"type": "string"},
                                    "style": {"type": "string", "enum": ["primary", "danger", "default"]},
                                    "input": {"type": "object"},
                                },
                                "required": ["id", "label"],
                            },
                        ],
                    },
                    "description": "New actions (replaces existing)",
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                },
                "agent_id": {
                    "type": "string",
                    "description": "Agent ID (if using multi-agent mode)",
                },
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "pngr_delete",
        "description": "Delete an item from the queue. The item is permanently removed from the thread.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "The item UUID to delete"},
                "agent_id": {
                    "type": "string",
                    "description": "Agent ID (if using multi-agent mode)",
                },
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "pngr_resolve",
        "description": "Auto-resolve an action item (agent-side resolution, no human needed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string"},
                "note": {"type": "string", "description": "Resolution note"},
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "pngr_register_agent",
        "description": (
            "Register a new agent with a name, personality (color, emoji), and description. "
            "Requires user auth (pngr login). Returns the agent ID and API key. "
            "The color is used as the agent's name text color in the inbox across dark and light themes — "
            "pick a vivid, saturated mid-luminance hue readable on both #0a0a0a/#1a1a1a and #ffffff card backgrounds. "
            "Avoid pastels (low contrast on white) and near-black/near-white colors."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Agent display name (e.g. 'deploy-bot')"},
                "project": {"type": "string", "description": "Project name (default: 'default')"},
                "emoji": {
                    "type": "string",
                    "description": "Single emoji representing the agent's role (e.g. '🚀' for deploys, '🔧' for build, '🔍' for reviews, '🤖' generic).",
                },
                "color": {
                    "type": "string",
                    "description": (
                        "Hex color like '#06b6d4'. Used as the agent name text color in the inbox; must be readable on both dark and light card backgrounds. "
                        "Good defaults from the built-in palette: "
                        "#06b6d4 (cyan), #8b5cf6 (violet), #f97316 (orange), #22c55e (green), #ec4899 (pink), "
                        "#eab308 (yellow), #3b82f6 (blue), #ef4444 (red), #14b8a6 (teal), #a855f7 (purple). "
                        "Avoid pastels and near-black/near-white. Auto-assigned from the palette if omitted."
                    ),
                },
                "description": {"type": "string", "description": "What this agent does"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "pngr_update_agent",
        "description": (
            "Update an agent's personality — name, color, emoji, or description. Use this to customize how the agent appears in the Pngr inbox. "
            "When changing color, pick a vivid mid-luminance hue readable on both dark (#0a0a0a/#1a1a1a) and light (#ffffff) backgrounds. "
            "Avoid pastels and near-black/near-white."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "Agent ID to update"},
                "name": {"type": "string", "description": "New display name"},
                "emoji": {
                    "type": "string",
                    "description": "Single emoji representing the agent's role (e.g. '🔧', '🚀', '🔍', '🤖').",
                },
                "color": {
                    "type": "string",
                    "description": (
                        "New hex color like '#8b5cf6'. Must be readable on both dark and light card backgrounds. "
                        "Safe palette: #06b6d4, #8b5cf6, #f97316, #22c55e, #ec4899, #eab308, #3b82f6, #ef4444, #14b8a6, #a855f7. "
                        "Avoid pastels and near-black/near-white."
                    ),
                },
                "description": {"type": "string", "description": "New description"},
            },
            "required": ["agent_id"],
        },
    },
    {
        "name": "pngr_check_pending",
        "description": "Check for pending action items from previous sessions. Use this at the start of a new session to pick up items that were created before a restart. Returns all pending items with their current status — some may have been resolved by the human while the agent was offline.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _handle_tool_call(name: str, arguments: dict) -> Any:
    client = _get_client()

    if name == "pngr_create":
        from pngr_sdk.types import ActionType, Priority

        item = client.create(
            type=ActionType(arguments["type"]),
            title=arguments["title"],
            body=arguments.get("body", ""),
            actions=arguments.get("actions", []),
            priority=Priority(arguments.get("priority", "medium")),
            context=arguments.get("context"),
            topic=arguments.get("topic"),
            agent_id=arguments.get("agent_id"),
            expects_response=arguments.get("expects_response", False),
        )
        return f"Created item {item.id} [{item.priority}] {item.title}"

    elif name == "pngr_list_agents":
        import httpx as _httpx
        resp = _httpx.get(
            f"{client.base_url}/api/v1/agents",
            headers=client._headers,
        )
        resp.raise_for_status()
        agents = resp.json()
        return json.dumps([
            {"id": a["id"], "name": a["name"], "emoji": a.get("emoji"), "color": a.get("color"), "description": a.get("description")}
            for a in agents
        ])

    elif name == "pngr_create_and_wait":
        from pngr_sdk.types import ActionType, Priority

        timeout = arguments.get("timeout_seconds", 300)
        try:
            result = client.create_and_wait(
                type=ActionType(arguments["type"]),
                title=arguments["title"],
                body=arguments.get("body", ""),
                actions=arguments.get("actions", []),
                priority=Priority(arguments.get("priority", "medium")),
                context=arguments.get("context"),
                timeout_seconds=timeout,
            )
            return json.dumps({
                "item_id": result.id,
                "status": result.status,
                "action": result.action,
                "message": result.message,
            })
        except TimeoutError:
            return f"Timeout: no response within {timeout} seconds"

    elif name == "pngr_get":
        item = client.get(arguments["item_id"])
        return json.dumps({
            "id": item.id,
            "type": item.type,
            "title": item.title,
            "body": item.raw.get("body", ""),
            "actions": item.raw.get("actions", []),
            "status": item.status,
            "priority": item.priority,
            "action": item.action,
            "message": item.message,
        })

    elif name == "pngr_list":
        items = client.list(
            status=arguments.get("status"),
            limit=arguments.get("limit", 20),
        )
        return json.dumps([
            {"id": i.id, "type": i.type, "title": i.title, "status": i.status, "priority": i.priority}
            for i in items
        ])

    elif name == "pngr_update":
        from pngr_sdk.types import Priority
        item = client.update(
            item_id=arguments["item_id"],
            title=arguments.get("title"),
            body=arguments.get("body"),
            append_body=arguments.get("append_body"),
            actions=arguments.get("actions"),
            priority=Priority(arguments["priority"]) if arguments.get("priority") else None,
        )
        return json.dumps({
            "id": item.id,
            "title": item.title,
            "status": item.status,
            "priority": item.priority,
        })

    elif name == "pngr_delete":
        client.delete(arguments["item_id"])
        return f"Deleted item {arguments['item_id']}"

    elif name == "pngr_resolve":
        item = client.resolve(arguments["item_id"], note=arguments.get("note", ""))
        return f"Resolved item {item.id}"

    elif name == "pngr_register_agent":
        # register_agent needs user auth (Bearer token), not agent API key
        from pngr_sdk.client import Pngr as _P
        from pngr_sdk.auth import get_stored_token as _gst
        token = _gst()
        if not token:
            return "Error: Not authenticated. Run: pngr login"
        user_client = _P(token=token, base_url=_get_base_url())
        data = user_client.register_agent(
            name=arguments["name"],
            project=arguments.get("project", "default"),
            emoji=arguments.get("emoji"),
            color=arguments.get("color"),
            description=arguments.get("description"),
        )
        return json.dumps({
            "agent_id": data["id"],
            "name": data["name"],
            "api_key": data.get("api_key"),
            "color": data.get("color"),
            "emoji": data.get("emoji"),
        })

    elif name == "pngr_update_agent":
        agent_id = arguments["agent_id"]
        payload = {}
        for field in ("name", "emoji", "color", "description"):
            if field in arguments and arguments[field] is not None:
                payload[field] = arguments[field]

        # update_agent needs user auth (Bearer token)
        from pngr_sdk.auth import get_stored_token as _gst2
        import httpx as _httpx
        token = _gst2()
        headers = {"Authorization": f"Bearer {token}"} if token else client._headers
        resp = _httpx.patch(
            f"{_get_base_url()}/api/v1/agents/{agent_id}",
            json=payload,
            headers=headers,
        )
        resp.raise_for_status()
        data = resp.json()
        return json.dumps({
            "agent_id": data["id"],
            "name": data["name"],
            "color": data.get("color"),
            "emoji": data.get("emoji"),
            "description": data.get("description"),
        })

    elif name == "pngr_check_pending":
        items = client.check_pending()
        if not items:
            return "No pending items from previous sessions."
        resolved = [i for i in items if i.status in ("resolved", "dismissed", "auto_resolved", "responded")]
        still_open = [i for i in items if i.status not in ("resolved", "dismissed", "auto_resolved", "responded")]
        parts = []
        if resolved:
            parts.append(f"{len(resolved)} item(s) resolved since last session:")
            for i in resolved:
                parts.append(f"  - [{i.type}] {i.title} → {i.action or i.status}" + (f": {i.message}" if i.message else ""))
        if still_open:
            parts.append(f"{len(still_open)} item(s) still waiting for human response:")
            for i in still_open:
                parts.append(f"  - [{i.type}] {i.title} (status: {i.status})")
        return "\n".join(parts)

    else:
        raise ValueError(f"Unknown tool: {name}")


async def main():
    """Run the MCP server over stdio."""
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await asyncio.get_event_loop().connect_read_pipe(lambda: protocol, sys.stdin.buffer)

    async def write(msg: dict):
        line = json.dumps(msg) + "\n"
        sys.stdout.write(line)
        sys.stdout.flush()

    while True:
        line = await reader.readline()
        if not line:
            break

        try:
            request = json.loads(line.decode())
        except json.JSONDecodeError:
            continue

        method = request.get("method", "")
        req_id = request.get("id")

        if method == "initialize":
            # Check for pending items from previous sessions
            pending_note = ""
            try:
                from pngr_sdk.pending import list_pending
                pending = list_pending()
                if pending:
                    pending_note = f" — {len(pending)} pending item(s) from previous sessions. Use pngr_check_pending to review."
            except Exception:
                pass

            await write({
                "jsonrpc": JSONRPC_VERSION,
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "pngr", "version": "0.1.0", "description": f"Pngr Agent Action Queue{pending_note}"},
                },
            })

        elif method == "notifications/initialized":
            pass  # Client acknowledged init

        elif method == "tools/list":
            await write({
                "jsonrpc": JSONRPC_VERSION,
                "id": req_id,
                "result": {"tools": TOOLS},
            })

        elif method == "tools/call":
            tool_name = request["params"]["name"]
            tool_args = request["params"].get("arguments", {})
            try:
                result = _handle_tool_call(tool_name, tool_args)
                await write({
                    "jsonrpc": JSONRPC_VERSION,
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(result)}],
                    },
                })
            except Exception as e:
                await write({
                    "jsonrpc": JSONRPC_VERSION,
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {e}"}],
                        "isError": True,
                    },
                })

        elif req_id is not None:
            await write({
                "jsonrpc": JSONRPC_VERSION,
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            })


if __name__ == "__main__":
    asyncio.run(main())

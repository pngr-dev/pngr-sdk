"""Pngr MCP Server — lets any MCP client (Claude Code, Cursor, Claude Web, etc.)
create action items.

DEFAULT USAGE FOR LLMS:
  Use `pngr_create` (one-way, fire-and-forget) by default. You do NOT wait.
  If you also need the user's response later, set `expects_response=true` and
  attach a `resume_context` blob — then, in a later session, call
  `pngr_check_pending` to retrieve any user replies together with the context
  you stored. Acknowledge each picked-up item with `pngr_acknowledge`.

  Only use `pngr_create_and_wait` when you genuinely can and will block
  synchronously for a short answer — it has a hard timeout and the waiting
  session may die before the user replies. If that happens, the item is still
  durably queued; a later session will pick it up via `pngr_check_pending`.

Tools:
  - pngr_create           : default; one-way message (optionally + resume_context)
  - pngr_check_pending    : poll for user replies waiting for this agent
  - pngr_acknowledge      : confirm you picked up a reply (AWAITING_PICKUP -> RESOLVED)
  - pngr_create_and_wait  : short synchronous block (use sparingly — has timeout)
  - pngr_get / pngr_list  : inspect items
  - pngr_update / pngr_delete / pngr_resolve
  - pngr_register_agent / pngr_update_agent / pngr_list_agents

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
            "DEFAULT TOOL FOR SENDING A MESSAGE TO THE HUMAN. One-way, does not block. "
            "This should be your go-to choice whenever you want to notify or ask the user something.\n\n"
            "TWO MODES:\n"
            "1) Pure fire-and-forget (default, expects_response=false): a notification — build "
            "finished, deploy done, error report. The inbox hides action buttons and the reply box "
            "because there is no path back to you. Only `Dismiss` is shown so the user can clear it.\n"
            "2) Deferred-reply (expects_response=true + resume_context): you want an answer but you "
            "will NOT wait here. Set `expects_response=true` AND attach a `resume_context` blob "
            "describing what to do when a future session picks up the reply. The inbox then shows "
            "the full action buttons and reply textarea. When the user responds, the item moves to "
            "AWAITING_PICKUP; a later session calls `pngr_check_pending` to retrieve the reply + "
            "your resume_context, does the work, then calls `pngr_acknowledge`.\n\n"
            "AVOID `pngr_create_and_wait` UNLESS you truly need to block synchronously for a short "
            "answer. It has a timeout and your session may die before the user replies. Prefer the "
            "deferred-reply pattern above for anything non-immediate.\n\n"
            "CROSS-PLATFORM: resume_context is plain JSON — works identically on Claude Code and "
            "Claude Web. For Claude Web, prefer a `link` URL you can fetch later; for Claude Code, "
            "you can also use `plan_file` paths in the repo."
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
                        "Set true when you want the user's reply but will NOT block here — a "
                        "later session will pick it up via `pngr_check_pending` and acknowledge "
                        "via `pngr_acknowledge`. When true, you SHOULD also pass `resume_context` "
                        "so the picking-up session has enough breadcrumbs to continue. Default "
                        "false — the inbox hides action buttons for true fire-and-forget."
                    ),
                    "default": False,
                },
                "resume_context": {
                    "type": "object",
                    "description": (
                        "Breadcrumbs attached to the item so a later session can resume. Use when "
                        "`expects_response=true`. Recommended shape: {info: 'short summary of what "
                        "to do next', link: 'https://...'}. `link` is preferred for cross-platform "
                        "use (Claude Web + Claude Code both can fetch URLs). Claude Code agents may "
                        "also include `plan_file`, `branch`, or other local references. Max 32KB."
                    ),
                    "properties": {
                        "info": {"type": "string", "description": "Short free-text summary of what to do when the reply arrives."},
                        "link": {"type": "string", "description": "URL the resuming session can fetch for more detail. Preferred for cross-platform."},
                        "plan_file": {"type": "string", "description": "Path to a plan/state file (Claude Code only)."},
                        "branch": {"type": "string", "description": "Git branch the work is on (Claude Code only)."},
                    },
                    "additionalProperties": True,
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
            "SHORT SYNCHRONOUS WAIT. Creates an item and blocks the current tool call until the "
            "user responds or the timeout fires (default 300s, hard max).\n\n"
            "PREFER `pngr_create` + `pngr_check_pending` FOR MOST CASES. Use this tool only when "
            "you genuinely expect the user to answer within a minute or two AND you can hold the "
            "session open. If the session dies mid-wait, or the timeout hits before the user "
            "replies, the item is still durably queued — a later session will pick it up via "
            "`pngr_check_pending`. In that case, also pass `resume_context` so the later session "
            "knows what to do.\n\n"
            "On timeout this raises — catch it and continue; the item is not lost."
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
                "resume_context": {
                    "type": "object",
                    "description": (
                        "Breadcrumbs attached to the item in case this wait times out or the "
                        "session dies. A later session reading `pngr_check_pending` will see "
                        "this blob alongside the user's reply. Same shape as `pngr_create.resume_context`."
                    ),
                    "additionalProperties": True,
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
                    "enum": [
                        "open",
                        "snoozed",
                        "responded",
                        "awaiting_pickup",
                        "resolved",
                        "dismissed",
                    ],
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
        "description": (
            "POLL FOR USER REPLIES WAITING FOR THIS AGENT. Call this at the start of a new session "
            "— and any time you want to see if the user has responded to earlier items — to pick up "
            "replies that arrived while no agent was listening.\n\n"
            "Returns items in AWAITING_PICKUP for this agent, each with the user's action + message "
            "and the `resume_context` you attached at creation time. Work through each item (read "
            "resume_context, do the implied work, optionally fetch resume_context.link or read "
            "resume_context.plan_file), then call `pngr_acknowledge` on each so it moves to RESOLVED.\n\n"
            "Works identically on Claude Code and Claude Web — the query runs server-side against "
            "the authenticated agent's queue."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {
                    "type": "string",
                    "description": "Optional — which agent's queue to poll. If omitted, uses the default/first agent.",
                },
            },
        },
    },
    {
        "name": "pngr_acknowledge",
        "description": (
            "CONFIRM YOU PICKED UP A USER REPLY. After reading an item returned by "
            "`pngr_check_pending` and doing the work it implies, call this to move the item from "
            "AWAITING_PICKUP to RESOLVED. This closes the loop so the human sees 'Resolved' in "
            "the inbox instead of a lingering 'waiting for agent' chip.\n\n"
            "Idempotent: acknowledging an already-resolved item is a no-op. Failing to acknowledge "
            "means the item will keep surfacing in `pngr_check_pending` on future sessions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string", "description": "The item UUID to acknowledge."},
                "note": {
                    "type": "string",
                    "description": "Optional note about what you did with the user's reply.",
                },
            },
            "required": ["item_id"],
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
            resume_context=arguments.get("resume_context"),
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
                resume_context=arguments.get("resume_context"),
            )
            return json.dumps({
                "item_id": result.id,
                "status": result.status,
                "action": result.action,
                "message": result.message,
                "resume_context": result.resume_context,
            })
        except TimeoutError:
            return (
                f"Timeout: no response within {timeout} seconds. The item is still durably "
                f"queued — a later session calling pngr_check_pending will see any reply."
            )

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
        items = client.check_pending(agent_id=arguments.get("agent_id"))
        if not items:
            return "No pending items. Nothing to pick up."

        awaiting = [i for i in items if i.status == "awaiting_pickup"]
        terminal = [i for i in items if i.status in ("resolved", "dismissed", "auto_resolved")]
        still_open = [
            i for i in items
            if i.status not in ("awaiting_pickup", "resolved", "dismissed", "auto_resolved")
        ]

        payload: dict = {"summary": "", "awaiting_pickup": [], "other": []}

        if awaiting:
            payload["awaiting_pickup"] = [
                {
                    "item_id": i.id,
                    "type": i.type,
                    "title": i.title,
                    "user_action": i.action,
                    "user_message": i.message,
                    "resume_context": i.resume_context,
                }
                for i in awaiting
            ]
            payload["summary"] += (
                f"{len(awaiting)} item(s) awaiting your pickup. Read resume_context on each, "
                f"do the implied work, then call pngr_acknowledge(item_id) to close the loop. "
            )

        if terminal or still_open:
            payload["other"] = [
                {"item_id": i.id, "title": i.title, "status": i.status, "user_action": i.action}
                for i in (terminal + still_open)
            ]

        if not payload["summary"]:
            payload["summary"] = "No items awaiting pickup; any listed under 'other' are informational."

        return json.dumps(payload)

    elif name == "pngr_acknowledge":
        item = client.acknowledge(arguments["item_id"], note=arguments.get("note", ""))
        return f"Acknowledged item {item.id} — now {item.status}."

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

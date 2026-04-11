"""Pendex MCP Server — lets any MCP client (Claude Code, Cursor, etc.) create action items.

Tools:
  - pendex_create: Create an action item in the queue
  - pendex_create_and_wait: Create an item and wait for human response
  - pendex_get: Get an item's current status
  - pendex_list: List items in the queue
  - pendex_resolve: Auto-resolve an item

Usage:
  As a stdio MCP server (add to Claude Code config):
    {
      "mcpServers": {
        "pendex": {
          "command": "python",
          "args": ["-m", "pendex_sdk.mcp_server"],
          "env": {
            "PENDEX_API_KEY": "dk_...",
            "PENDEX_BASE_URL": "http://localhost:8000"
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

# Config from environment (all optional — auto-discovers from ~/.pendex/)
API_KEY = os.environ.get("PENDEX_API_KEY", "")
BASE_URL = os.environ.get("PENDEX_BASE_URL", "")

# Cached client
_client_cache = None


def _get_base_url() -> str:
    """Get the Pendex server URL from env or stored credentials."""
    if BASE_URL:
        return BASE_URL
    from pendex_sdk.auth import get_stored_credentials
    creds = get_stored_credentials()
    if creds and creds.get("base_url"):
        return creds["base_url"]
    return "http://localhost:8000"


def _get_client():
    """Get or create a Pendex client. Auto-discovers credentials and agent.

    Priority:
    1. PENDEX_API_KEY env var (explicit agent key)
    2. Cached agent key from ~/.pendex/agent.json
    3. Auto-register agent using stored user token from `pendex login`
    """
    from pendex_sdk.client import Pendex

    global _client_cache
    if _client_cache:
        return _client_cache

    base_url = _get_base_url()

    # Option 1: Explicit API key from env (single-agent mode)
    if API_KEY:
        _client_cache = Pendex(api_key=API_KEY, base_url=base_url)
        return _client_cache

    # Option 2: User token (multi-agent mode — LLM picks agent per call)
    from pendex_sdk.auth import get_stored_token
    token = get_stored_token()
    if not token:
        raise RuntimeError(
            "Not authenticated. Run: pendex login --url <server-url>"
        )

    _client_cache = Pendex(token=token, base_url=base_url)
    return _client_cache


def _load_cached_agent_key() -> str | None:
    """Load cached agent API key from ~/.pendex/agent.json"""
    from pathlib import Path
    agent_file = Path.home() / ".pendex" / "agent.json"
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
    agent_file = Path.home() / ".pendex" / "agent.json"
    if agent_file.exists():
        agent_file.unlink()


def _save_cached_agent_key(api_key: str, agent_id: str):
    """Save agent API key to ~/.pendex/agent.json for reuse across sessions."""
    from pathlib import Path
    agent_file = Path.home() / ".pendex" / "agent.json"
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
        "name": "pendex_create",
        "description": "Create an action item in the Pendex queue. Use this when you need human approval, want to ask the user a question, report an error, or notify them of a completion.",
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
                    "description": "Agent ID to send as. Use pendex_list_agents to see available agents. If omitted, uses the default agent.",
                },
            },
            "required": ["type", "title", "actions"],
        },
    },
    {
        "name": "pendex_list_agents",
        "description": "List all agents you own. Returns agent IDs, names, emojis, and colors. Use this to find the right agent_id when creating items.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "pendex_create_and_wait",
        "description": "Create an action item and wait for the human to respond. Blocks until the item is resolved or timeout is reached. Use this when you need the human's answer before continuing.",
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
        "name": "pendex_get",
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
        "name": "pendex_list",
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
        "name": "pendex_resolve",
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
        "name": "pendex_register_agent",
        "description": "Register a new agent with a name, personality (color, emoji), and description. Requires user auth (pendex login). Returns the agent ID and API key.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Agent display name (e.g. 'deploy-bot')"},
                "project": {"type": "string", "description": "Project name (default: 'default')"},
                "emoji": {"type": "string", "description": "Emoji for the agent (e.g. '🚀')"},
                "color": {"type": "string", "description": "Hex color (e.g. '#f97316'). Auto-assigned if not set."},
                "description": {"type": "string", "description": "What this agent does"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "pendex_update_agent",
        "description": "Update an agent's personality — name, color, emoji, or description. Use this to customize how the agent appears in the Pendex inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "Agent ID to update"},
                "name": {"type": "string", "description": "New display name"},
                "emoji": {"type": "string", "description": "New emoji (e.g. '🔧')"},
                "color": {"type": "string", "description": "New hex color (e.g. '#8b5cf6')"},
                "description": {"type": "string", "description": "New description"},
            },
            "required": ["agent_id"],
        },
    },
    {
        "name": "pendex_check_pending",
        "description": "Check for pending action items from previous sessions. Use this at the start of a new session to pick up items that were created before a restart. Returns all pending items with their current status — some may have been resolved by the human while the agent was offline.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _handle_tool_call(name: str, arguments: dict) -> Any:
    client = _get_client()

    if name == "pendex_create":
        from pendex_sdk.types import ActionType, Priority

        item = client.create(
            type=ActionType(arguments["type"]),
            title=arguments["title"],
            body=arguments.get("body", ""),
            actions=arguments.get("actions", []),
            priority=Priority(arguments.get("priority", "medium")),
            context=arguments.get("context"),
            topic=arguments.get("topic"),
            agent_id=arguments.get("agent_id"),
        )
        return f"Created item {item.id} [{item.priority}] {item.title}"

    elif name == "pendex_list_agents":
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

    elif name == "pendex_create_and_wait":
        from pendex_sdk.types import ActionType, Priority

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

    elif name == "pendex_get":
        item = client.get(arguments["item_id"])
        return json.dumps({
            "id": item.id,
            "type": item.type,
            "title": item.title,
            "status": item.status,
            "priority": item.priority,
            "action": item.action,
            "message": item.message,
        })

    elif name == "pendex_list":
        items = client.list(
            status=arguments.get("status"),
            limit=arguments.get("limit", 20),
        )
        return json.dumps([
            {"id": i.id, "type": i.type, "title": i.title, "status": i.status, "priority": i.priority}
            for i in items
        ])

    elif name == "pendex_resolve":
        item = client.resolve(arguments["item_id"], note=arguments.get("note", ""))
        return f"Resolved item {item.id}"

    elif name == "pendex_register_agent":
        # register_agent needs user auth (Bearer token), not agent API key
        from pendex_sdk.client import Pendex as _P
        from pendex_sdk.auth import get_stored_token as _gst
        token = _gst()
        if not token:
            return "Error: Not authenticated. Run: pendex login"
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

    elif name == "pendex_update_agent":
        agent_id = arguments["agent_id"]
        payload = {}
        for field in ("name", "emoji", "color", "description"):
            if field in arguments and arguments[field] is not None:
                payload[field] = arguments[field]

        # update_agent needs user auth (Bearer token)
        from pendex_sdk.auth import get_stored_token as _gst2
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

    elif name == "pendex_check_pending":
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
                from pendex_sdk.pending import list_pending
                pending = list_pending()
                if pending:
                    pending_note = f" — {len(pending)} pending item(s) from previous sessions. Use pendex_check_pending to review."
            except Exception:
                pass

            await write({
                "jsonrpc": JSONRPC_VERSION,
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "pendex", "version": "0.1.0", "description": f"Pendex Agent Action Queue{pending_note}"},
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

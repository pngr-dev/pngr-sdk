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

# Config from environment
API_KEY = os.environ.get("PENDEX_API_KEY", "")
BASE_URL = os.environ.get("PENDEX_BASE_URL", "http://localhost:8000")


def _get_client():
    from pendex_sdk import Dispatch
    from pendex_sdk.auth import get_stored_token

    key = API_KEY
    if not key:
        # Fall back to stored credentials for user-authenticated usage
        token = get_stored_token()
        if token:
            key = token
    if not key:
        raise RuntimeError("No API key. Set PENDEX_API_KEY or run: dispatch login")
    return Pendex(api_key=key, base_url=BASE_URL)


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
                    "items": {"type": "string"},
                    "description": "Available actions (e.g. ['approve', 'reject'] for approvals, ['respond'] for questions, ['retry', 'dismiss'] for errors, ['acknowledge'] for completions)",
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
            },
            "required": ["type", "title", "actions"],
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
        )
        return f"Created item {item.id} [{item.priority}] {item.title}"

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

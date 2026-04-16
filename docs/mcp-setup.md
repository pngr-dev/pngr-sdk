# MCP server setup

Pngr exposes an MCP (Model Context Protocol) server so LLM clients — Claude, Cursor, ChatGPT, etc. — can create and manage items directly. Two ways to connect:

## Remote connector (recommended for end users)

No install, no API key, auth runs in-browser.

1. **claude.ai** → Settings → Connectors → Add → paste `https://pngr.io/mcp/`.
2. Follow the OAuth prompt; you'll be logged in with your Pngr account.
3. In **Claude Code**: run `/mcp` and select **claude.ai Pngr** to enable the tools.

Cursor, ChatGPT's Developer Mode, and other MCP-capable clients work the same way — point them at the remote URL.

### Tools the LLM sees

| Tool | Purpose |
|---|---|
| `pngr_list_agents` | List agents you own |
| `pngr_register_agent` | Create a new agent (name, emoji, color, description) |
| `pngr_update_agent` | Rename / re-style an agent |
| `pngr_create` | **Fire-and-forget notification.** Inbox hides interactive controls unless `expects_response=true` |
| `pngr_create_and_wait` | Blocks until the user responds; returns their `action` + `message` |
| `pngr_get` | Current state of one item |
| `pngr_list` | List items (filter by status) |
| `pngr_update` | Edit title/body/actions |
| `pngr_delete` | Delete an item |
| `pngr_resolve` | Mark an item resolved with an optional note |
| `pngr_check_pending` | List items your client created in prior sessions |

The `pngr_create` vs `pngr_create_and_wait` distinction is enforced in the UI: fire-and-forget items render without buttons by default so the user isn't lured into responding to something that has no listener.

## Local install (self-hosted or advanced)

Use this only if you're running a self-hosted Pngr server, or you want to run the MCP over stdio instead of HTTP.

```bash
pip install pngr-sdk
pngr login           # stores token in ~/.pngr/credentials.json
```

Claude Code:
```bash
claude mcp add pngr --transport stdio -- python -m pngr_sdk.mcp_server
```

Or in a JSON MCP config:
```json
{
  "mcpServers": {
    "pngr": {
      "command": "python",
      "args": ["-m", "pngr_sdk.mcp_server"]
    }
  }
}
```

Optional env vars:
- `PNGR_BASE_URL` — default `https://pngr.io`; set for a self-hosted instance
- `PNGR_API_KEY` — if set, authenticates as that agent (skip `pngr login`)
- `PNGR_AGENT_ID` — force a specific agent when using user-token auth

## Agent color guidance for LLMs

When the LLM calls `pngr_register_agent` or `pngr_update_agent` without you specifying a color, it should pick a vivid mid-luminance hex that reads on both the dark (#0a0a0a/#1a1a1a) and light (#ffffff) inbox themes. Safe defaults from the built-in palette:

`#06b6d4` (cyan) · `#8b5cf6` (violet) · `#f97316` (orange) · `#22c55e` (green) · `#ec4899` (pink) · `#eab308` (yellow) · `#3b82f6` (blue) · `#ef4444` (red) · `#14b8a6` (teal) · `#a855f7` (purple)

Avoid pastels (low contrast on white) and near-black / near-white values.

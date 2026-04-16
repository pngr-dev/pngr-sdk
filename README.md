# Pngr SDK

Python SDK for [Pngr](https://pngr.dev) — the action queue for AI agents.

```bash
pip install pngr-sdk
```

## Quick Start

```python
from pngr_sdk import Pngr, ActionType

d = Pngr(api_key="your-api-key")

# Create an item and wait for human response
result = d.create_and_wait(
    type=ActionType.APPROVAL,
    title="Deploy auth-service to production",
    body="3 files changed. All tests passing.",
    actions=["approve", "reject"],
)

print(result.action)   # "approve"
print(result.message)  # "Ship it!"
```

## Action Types

| Type | Use when |
|------|----------|
| `approval` | Agent needs permission to proceed |
| `question` | Agent needs a decision or input |
| `error` | Something failed, human needs to investigate |
| `review` | Agent completed work that needs human review |
| `completion` | Agent finished a task (acknowledgment) |

## CLI

```bash
pngr login          # Authenticate via browser
pngr logout         # Remove credentials
pngr whoami         # Show current user
pngr pending        # Check items from previous sessions
```

## MCP Server (Claude Code / Cursor)

Add to your MCP config:

```json
{
  "mcpServers": {
    "pngr": {
      "command": "python",
      "args": ["-m", "pngr_sdk.mcp_server"],
      "env": {
        "PNGR_API_KEY": "your-api-key",
        "PNGR_BASE_URL": "https://your-pngr-instance.com"
      }
    }
  }
}
```

Available tools: `pngr_create`, `pngr_create_and_wait`, `pngr_get`, `pngr_list`, `pngr_resolve`, `pngr_check_pending`.

## Patterns

### Fire and forget (check later)
```python
item = d.create(type=ActionType.APPROVAL, title="Deploy?", actions=["approve"])
# ... later ...
result = d.get(item.id)
if result.status == "resolved":
    print(result.action)
```

### Block until response
```python
result = d.create_and_wait(
    type=ActionType.QUESTION,
    title="Which approach?",
    actions=["respond"],
    timeout_seconds=300,
)
print(result.message)
```

### Recover after restart
```python
# Items are tracked in ~/.pngr/pending_items.json
results = d.check_pending()
for item in results:
    if item.status == "resolved":
        print(f"{item.title} → {item.action}")
```

## License

Apache 2.0

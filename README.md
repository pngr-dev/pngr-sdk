# Pendex SDK

Python SDK for [Pendex](https://pendex.dev) — the action queue for AI agents.

```bash
pip install pendex-sdk
```

## Quick Start

```python
from pendex_sdk import Pendex, ActionType

d = Pendex(api_key="your-api-key")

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
pendex login          # Authenticate via browser
pendex logout         # Remove credentials
pendex whoami         # Show current user
pendex pending        # Check items from previous sessions
```

## MCP Server (Claude Code / Cursor)

Add to your MCP config:

```json
{
  "mcpServers": {
    "pendex": {
      "command": "python",
      "args": ["-m", "pendex_sdk.mcp_server"],
      "env": {
        "PENDEX_API_KEY": "your-api-key",
        "PENDEX_BASE_URL": "https://your-pendex-instance.com"
      }
    }
  }
}
```

Available tools: `pendex_create`, `pendex_create_and_wait`, `pendex_get`, `pendex_list`, `pendex_resolve`, `pendex_check_pending`.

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
# Items are tracked in ~/.pendex/pending_items.json
results = d.check_pending()
for item in results:
    if item.status == "resolved":
        print(f"{item.title} → {item.action}")
```

## License

Apache 2.0

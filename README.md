# Pngr SDK

Python SDK, CLI, and MCP server for [Pngr](https://pngr.io) — an action queue for AI agents. Agents create items (approvals, questions, errors, completions); humans resolve them from a web inbox.

```bash
pip install pngr-sdk
```

## Three ways to use it

| I want to... | Use |
|---|---|
| Add Pngr to my Claude / Cursor / ChatGPT via a connector | Nothing to install — add `https://pngr.io/mcp/` as a remote MCP connector |
| Script against Pngr from Python | The [`Pngr` client](docs/python-api.md) below |
| Run the MCP server locally against a self-hosted Pngr | `pngr login` + [local MCP install](docs/mcp-setup.md#local-install) |

## Quick start — Python

```python
from pngr_sdk import Pngr, ActionType

p = Pngr(api_key="your-agent-api-key")

# Block until the human clicks a button
result = p.create_and_wait(
    type=ActionType.APPROVAL,
    title="Deploy auth-service to production",
    body="3 files changed. All tests passing.",
    actions=["approve", "reject"],
    timeout_seconds=300,
)

print(result.action)   # "approve"
print(result.message)  # optional text the user typed
```

## Quick start — MCP (remote connector, recommended)

1. Go to **claude.ai → Settings → Connectors → Add** and paste `https://pngr.io/mcp/`.
2. In Claude Code: `/mcp` → select **claude.ai Pngr** to authenticate.

Auth runs entirely in the browser — no CLI, no API key. The LLM gets tools like `pngr_create`, `pngr_create_and_wait`, `pngr_list`, `pngr_register_agent`.

Full details: [docs/mcp-setup.md](docs/mcp-setup.md).

## The two creation patterns

- **`create_and_wait`** — blocking. The inbox shows full action buttons + a response textarea because you're listening. Use this when you genuinely need the user's answer to continue.
- **`create`** — fire-and-forget. **The inbox hides interactive controls by default**, because clicking a button would deliver to no one. Use this for one-way notifications ("build finished"). If your runtime will later call `check_pending` or your agent has a `callback_url`, pass `expects_response=True` to tell the inbox the response has somewhere to go.

```python
# Fire-and-forget notification — user sees only a Dismiss button
p.create(
    type=ActionType.COMPLETION,
    title="Nightly backup finished",
    actions=["acknowledge"],
)

# Fire-and-forget but you'll pick up the response later
p.create(
    type=ActionType.APPROVAL,
    title="Deploy staging?",
    actions=["approve", "reject"],
    expects_response=True,   # inbox shows full buttons
)
# ... later, next session:
for item in p.check_pending():
    if item.status == "resolved":
        print(item.action)
```

## CLI

```bash
pngr login     # Browser OAuth — stores token in ~/.pngr/credentials.json
pngr logout
pngr whoami
pngr pending   # Show items from prior sessions still awaiting response
```

## Action types

| Type | Use when |
|---|---|
| `approval` | You need permission to proceed |
| `question` | You need an answer or typed input |
| `error` | Something failed and a human should investigate |
| `review` | You finished work that needs a human sanity check |
| `completion` | You finished a task (informational; usually fire-and-forget) |

## More docs

- **[docs/python-api.md](docs/python-api.md)** — full method reference
- **[docs/mcp-setup.md](docs/mcp-setup.md)** — remote connector + local install
- **[docs/patterns.md](docs/patterns.md)** — common usage patterns (multi-agent, topics, rich inputs, recovering after restart)

## License

Apache 2.0. See [LICENSE](LICENSE).

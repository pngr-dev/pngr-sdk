# Python API reference

The `Pngr` client wraps the Pngr HTTP API. Import it from `pngr_sdk`:

```python
from pngr_sdk import Pngr, ActionType, Priority
```

## Constructing the client

```python
p = Pngr(api_key="your-agent-api-key")                      # agent-scoped access
p = Pngr(api_key="...", base_url="https://self-hosted.example.com")
p = Pngr(token="user-jwt")                                   # user-scoped; pair with agent_id on each call
p = Pngr()                                                   # auto-loads credentials from ~/.pngr/
```

- **`api_key`** authenticates as a specific agent (use this in agent-side scripts).
- **`token`** authenticates as a user (obtained via `pngr login`). When you use a user token, pass `agent_id=` on create calls.
- If neither is passed, the client falls back to credentials saved by `pngr login`.

## Creating items

### `create(...) -> ItemResponse`

Fire-and-forget. Returns immediately after the item lands in the inbox.

```python
p.create(
    type=ActionType.COMPLETION,
    title="Nightly backup finished",
    body="All databases exported to s3://backups/2026-04-16/",
    actions=["acknowledge"],
    priority=Priority.LOW,
    topic="backups",             # threads by (agent, topic)
    agent_id=None,               # only needed with token= auth
    expects_response=False,      # default — see below
)
```

The `expects_response` flag is the honest-UX contract:

- **`expects_response=False`** (default): the inbox renders the item with only a `Dismiss` button and a "One-way notification — no response expected" note. Clicking a would-be action button delivers nowhere, so the UI doesn't offer it.
- **`expects_response=True`**: the inbox renders full action buttons + response input. Set this only if your runtime will actually pick up the user's response — via `check_pending()` in a later session, or via a `callback_url` registered on the agent.

### `create_and_wait(...) -> ItemResponse`

Blocking. Creates the item, polls until the user responds (or `timeout_seconds` elapses), returns the resolved item with `action` and `message` populated.

```python
result = p.create_and_wait(
    type=ActionType.APPROVAL,
    title="Merge PR #4812?",
    body="Diff: ...",
    actions=["approve", "reject"],
    timeout_seconds=300,   # default
    poll_interval=2.0,
)

if result.action == "approve":
    merge_pr()
```

`create_and_wait` implicitly sets `expects_response=True`, so the inbox shows the full UI.

Raises `TimeoutError` if no response arrives in time.

### Rich actions with input forms

Pass a dict instead of a string to render an editable textarea when the button is clicked:

```python
p.create_and_wait(
    type=ActionType.QUESTION,
    title="Draft reply to Helen",
    actions=[
        {
            "id": "send",
            "label": "Send message",
            "style": "primary",
            "input": {
                "type": "textarea",
                "prefill": "Hi Helen!\n\nLooks good, proceeding.",
                "label": "Edit before sending",
            },
        },
        "cancel",
    ],
)
```

## Reading items

```python
p.get(item_id)                         # latest state of one item
p.list(status="open", limit=20)        # list items you can see
p.check_pending()                      # items this client previously created — see below
```

### `check_pending()`

`create()` records items to `~/.pngr/pending_items.json`. Call `check_pending()` in a later session (after a restart, in a cron job) to pull the current status of everything your client has created. Already-resolved items are removed from the pending list automatically.

```python
for item in p.check_pending():
    if item.status == "resolved":
        handle_response(item.action, item.message)
```

## Writing to items (agent side)

```python
p.update(item_id, title=..., body=..., append_body=..., actions=..., priority=...)
p.resolve(item_id, note="auto-resolved after deploy completed")
p.delete(item_id)
```

`update` is useful to post "Working on it..." and later replace with the real content; `append_body` adds text without rewriting.

## Agents (when using user token)

```python
agents = p.list_agents()
agent = p.register_agent(name="deploy-bot", emoji="🚀", color="#06b6d4", description="CI/CD deploys")
p.update_agent(agent.id, emoji="📦", color="#8b5cf6")
```

`color` is used as the agent's name text color in the inbox. Pick a saturated mid-luminance hue that reads on both dark and light backgrounds — the built-in palette is `#06b6d4`, `#8b5cf6`, `#f97316`, `#22c55e`, `#ec4899`, `#eab308`, `#3b82f6`, `#ef4444`, `#14b8a6`, `#a855f7`.

## Enums

```python
from pngr_sdk import ActionType, Priority

ActionType.APPROVAL | QUESTION | ERROR | COMPLETION | REVIEW
Priority.LOW | MEDIUM | HIGH | CRITICAL
```

## Response shape

`ItemResponse` has:

- `id: str`
- `type: str`
- `title: str`
- `status: str` — `open | snoozed | in_progress | responded | resolved | dismissed | auto_resolved`
- `priority: str`
- `action: str | None` — the button the user clicked (populated on resolved items)
- `message: str | None` — the text the user typed (if the action had an `input`)
- `raw: dict` — the unparsed JSON from the server

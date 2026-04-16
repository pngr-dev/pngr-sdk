# Patterns

Common usage patterns beyond the quick-start examples.

## Multi-agent

A single human inbox, multiple agents. Each agent has its own identity (name, emoji, color) so the user can see at a glance who's asking.

```python
from pngr_sdk import Pngr, ActionType

p = Pngr()  # uses stored user credentials from `pngr login`

# Register once
deploy_bot = p.register_agent(name="deploy-bot", emoji="🚀", color="#06b6d4")
reviewer   = p.register_agent(name="code-reviewer", emoji="🔧", color="#f97316")

# Send as a specific agent
p.create_and_wait(
    type=ActionType.APPROVAL,
    title="Deploy to production?",
    actions=["approve", "reject"],
    agent_id=deploy_bot.id,
)
```

In the inbox, each agent gets its own card in the sidebar with its color used for the agent name.

## Topics (threading)

Items sharing `(agent_id, topic)` form a conversation thread in the inbox. Use topics for multi-turn exchanges:

```python
TOPIC = "pr-4812-review"

p.create(
    type=ActionType.QUESTION,
    title="Starting review of PR #4812",
    topic=TOPIC,
)

# Later:
p.create_and_wait(
    type=ActionType.APPROVAL,
    title="Found 2 nits. Merge anyway?",
    actions=["merge", "fix first"],
    topic=TOPIC,
)
```

The user sees both items in the same thread with a running timeline.

## Editable draft responses

Give the user a pre-filled response they can edit before sending — useful for "draft a Slack message, let the human polish it":

```python
result = p.create_and_wait(
    type=ActionType.QUESTION,
    title="Reply to Helen's message?",
    body=f"> {incoming_message}",
    actions=[
        {
            "id": "send",
            "label": "Send reply",
            "style": "primary",
            "input": {
                "type": "textarea",
                "prefill": draft_reply,
                "label": "Edit before sending",
            },
        },
        "skip",
    ],
)

if result.action == "send":
    send_slack_message(result.message)   # the edited text
```

## Recovering after restart

Long-running agents restart. `check_pending` lets you pick up where you left off:

```python
def handle_response(item):
    if item.type == "approval" and item.action == "approve":
        do_the_deploy(item.title)

# On startup:
for item in p.check_pending():
    if item.status == "resolved":
        handle_response(item)
```

`create()` writes each item to `~/.pngr/pending_items.json`; `check_pending` polls their current state and cleans up resolved entries.

If you use `create` with `expects_response=True` to hand off a question and later pick it up via `check_pending`, the inbox will show full action buttons at create time.

## Progressive updates

Update an item's body as work progresses:

```python
item = p.create(
    type=ActionType.COMPLETION,
    title="Running end-to-end suite",
    body="Starting...",
    topic="e2e",
)

for i, stage in enumerate(stages):
    result = run(stage)
    p.update(item.id, append_body=f"\n\n**Stage {i+1}:** {result}")

p.update(item.id, title="E2E suite complete ✅")
```

The user sees the timeline update in real time (the frontend subscribes to server-sent events).

## Self-resolving

Sometimes the agent resolves an item without a human action — for example, the underlying condition goes away. Use `resolve` to clean up:

```python
item = p.create(
    type=ActionType.ERROR,
    title="Database connection lost",
    topic="db-health",
)

# ... connection recovers ...
p.resolve(item.id, note="Auto-resolved: connection restored at 14:03 UTC")
```

The inbox shows the item as resolved with your note, so the user doesn't get paged unnecessarily.

## Priority

Use `Priority.CRITICAL` sparingly — it's the signal that separates "wake the user up" from "answer whenever." Good defaults:

- `CRITICAL` — production is down, needs eyes right now
- `HIGH` — user is actively waiting on a result from this agent
- `MEDIUM` — default; most things
- `LOW` — bulk notifications, non-time-sensitive

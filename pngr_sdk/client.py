import logging
import time
from dataclasses import dataclass, field

import httpx

from pngr_sdk.pending import add_pending, list_pending, remove_pending
from pngr_sdk.types import ActionType, Priority

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"resolved", "dismissed", "auto_resolved"}
# Statuses that unblock create_and_wait — the user has interacted in some way.
# Note: awaiting_pickup stays OUT of TERMINAL_STATUSES so check_pending can
# still surface the item to a later session until the agent acknowledges.
WAIT_EXIT_STATUSES = TERMINAL_STATUSES | {"responded", "awaiting_pickup"}
# Back-compat alias for older callers.
RESOLVED_STATUSES = WAIT_EXIT_STATUSES


@dataclass
class ItemResponse:
    id: str
    type: str
    title: str
    status: str
    priority: str
    action: str | None = None
    message: str | None = None
    resume_context: dict | None = None
    raw: dict = field(repr=False, default_factory=dict)


class Pngr:
    def __init__(
        self,
        api_key: str | None = None,
        token: str | None = None,
        base_url: str = "https://pngr.io",
    ):
        """Initialize Pngr client.

        Auth options (use one):
        - api_key: Agent API key (for agents creating items)
        - token: User JWT from `pngr login` (for user operations + item creation)
        - Neither: auto-loads from ~/.pngr/credentials.json
        """
        self.base_url = base_url.rstrip("/")

        if api_key:
            self._headers = {"X-API-Key": api_key}
        elif token:
            self._headers = {"Authorization": f"Bearer {token}"}
        else:
            # Try loading stored credentials
            from pngr_sdk.auth import get_stored_token
            stored = get_stored_token()
            if stored:
                self._headers = {"Authorization": f"Bearer {stored}"}
            else:
                self._headers = {}

    def register_agent(
        self,
        name: str,
        project: str = "default",
        callback_url: str | None = None,
        capabilities: list[str] | None = None,
        color: str | None = None,
        emoji: str | None = None,
        description: str | None = None,
    ) -> dict:
        """Register a new agent. Requires user auth (pngr login).

        Returns dict with agent info including api_key (shown once).
        The agent can set its own personality: color, emoji, description.
        """
        payload = {
            "name": name,
            "project": project,
            "callback_url": callback_url,
            "capabilities": capabilities or ["approval", "question", "error", "completion", "review"],
        }
        if color:
            payload["color"] = color
        if emoji:
            payload["emoji"] = emoji
        if description:
            payload["description"] = description

        resp = httpx.post(
            f"{self.base_url}/api/v1/agents",
            json=payload,
            headers=self._headers,
        )
        resp.raise_for_status()
        data = resp.json()

        # If we got an API key, switch to using it for subsequent calls
        if data.get("api_key"):
            self._headers = {"X-API-Key": data["api_key"]}

        return data

    def update_agent(
        self,
        agent_id: str,
        name: str | None = None,
        color: str | None = None,
        emoji: str | None = None,
        description: str | None = None,
    ) -> dict:
        """Update an agent's personality (name, color, emoji, description)."""
        payload = {}
        if name is not None:
            payload["name"] = name
        if color is not None:
            payload["color"] = color
        if emoji is not None:
            payload["emoji"] = emoji
        if description is not None:
            payload["description"] = description

        resp = httpx.patch(
            f"{self.base_url}/api/v1/agents/{agent_id}",
            json=payload,
            headers=self._headers,
        )
        resp.raise_for_status()
        return resp.json()

    def create(
        self,
        type: ActionType,
        title: str,
        body: str = "",
        context: dict | None = None,
        actions: list[str] | None = None,
        priority: Priority = Priority.MEDIUM,
        escalate_after_minutes: int | None = None,
        topic: str | None = None,
        agent_id: str | None = None,
        expects_response: bool = False,
        resume_context: dict | None = None,
    ) -> ItemResponse:
        payload = {
            "type": type.value,
            "title": title,
            "body": body,
            "context": context or {},
            "actions": actions or [],
            "priority": priority.value,
            "expects_response": expects_response,
        }
        if escalate_after_minutes is not None:
            payload["escalate_after_minutes"] = escalate_after_minutes
        if topic is not None:
            payload["topic"] = topic
        if agent_id is not None:
            payload["agent_id"] = agent_id
        if resume_context is not None:
            payload["resume_context"] = resume_context

        resp = httpx.post(
            f"{self.base_url}/api/v1/items",
            json=payload,
            headers=self._headers,
        )
        resp.raise_for_status()
        item = self._parse_item(resp.json())
        add_pending(item.id, item.type, item.title)
        return item

    def update(
        self,
        item_id: str,
        title: str | None = None,
        body: str | None = None,
        append_body: str | None = None,
        actions: list | None = None,
        priority: Priority | None = None,
    ) -> ItemResponse:
        payload = {}
        if title is not None:
            payload["title"] = title
        if body is not None:
            payload["body"] = body
        if append_body:
            payload["append_body"] = append_body
        if actions is not None:
            payload["actions"] = actions
        if priority:
            payload["priority"] = priority.value

        resp = httpx.patch(
            f"{self.base_url}/api/v1/items/{item_id}",
            json=payload,
            headers=self._headers,
        )
        resp.raise_for_status()
        return self._parse_item(resp.json())

    def delete(self, item_id: str) -> bool:
        resp = httpx.delete(
            f"{self.base_url}/api/v1/items/{item_id}",
            headers=self._headers,
        )
        resp.raise_for_status()
        remove_pending(item_id)
        return True

    def resolve(self, item_id: str, note: str = "") -> ItemResponse:
        resp = httpx.post(
            f"{self.base_url}/api/v1/items/{item_id}/resolve",
            json={"note": note},
            headers=self._headers,
        )
        resp.raise_for_status()
        return self._parse_item(resp.json())

    def _parse_item(self, data: dict) -> ItemResponse:
        # Extract action and message from the most recent responded event
        action = None
        message = None
        for event in reversed(data.get("events", [])):
            if event.get("event_type") == "responded":
                action = event.get("payload", {}).get("action")
                message = event.get("payload", {}).get("message")
                break
        return ItemResponse(
            id=data["id"],
            type=data["type"],
            title=data["title"],
            status=data["status"],
            priority=data["priority"],
            action=action,
            message=message,
            resume_context=data.get("resume_context"),
            raw=data,
        )

    def get(self, item_id: str) -> ItemResponse:
        resp = httpx.get(
            f"{self.base_url}/api/v1/items/{item_id}",
            headers=self._headers,
        )
        resp.raise_for_status()
        item = self._parse_item(resp.json())
        # Only drop from local pending once the item is truly terminal.
        # awaiting_pickup and responded items should persist so later sessions
        # can still surface them via check_pending.
        if item.status in TERMINAL_STATUSES:
            remove_pending(item.id)
        return item

    def acknowledge(self, item_id: str, note: str = "") -> ItemResponse:
        """Confirm this agent picked up and processed the user's response.
        Moves AWAITING_PICKUP -> RESOLVED. Idempotent: acking a resolved item
        returns the item unchanged.
        """
        resp = httpx.post(
            f"{self.base_url}/api/v1/items/{item_id}/acknowledge",
            json={"note": note},
            headers=self._headers,
        )
        resp.raise_for_status()
        item = self._parse_item(resp.json())
        remove_pending(item.id)
        return item

    def pickup_queue(self, agent_id: str | None = None) -> list[ItemResponse]:
        """Server-side query: items in AWAITING_PICKUP for the calling agent.
        Works cross-platform (Claude Code, Claude Web) without relying on
        local pending-file state.
        """
        params = {}
        if agent_id is not None:
            params["agent_id"] = agent_id
        resp = httpx.get(
            f"{self.base_url}/api/v1/items/pickup-queue",
            params=params,
            headers=self._headers,
        )
        resp.raise_for_status()
        return [self._parse_item(d) for d in resp.json()]

    def create_and_wait(
        self,
        type: ActionType,
        title: str,
        body: str = "",
        context: dict | None = None,
        actions: list[str] | None = None,
        priority: Priority = Priority.MEDIUM,
        escalate_after_minutes: int | None = None,
        topic: str | None = None,
        timeout_seconds: int = 300,
        poll_interval: float = 2.0,
        resume_context: dict | None = None,
    ) -> ItemResponse:
        """Create an item and block until a human responds or timeout is reached.

        Returns the item with action/message populated from the human's response.
        Raises TimeoutError if no response within timeout_seconds. On timeout
        the item stays durably queued; a later session can pick it up via
        pickup_queue() once the user responds.
        """
        item = self.create(
            type=type,
            title=title,
            body=body,
            context=context,
            actions=actions,
            priority=priority,
            escalate_after_minutes=escalate_after_minutes,
            topic=topic,
            expects_response=True,
            resume_context=resume_context,
        )

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            time.sleep(poll_interval)
            current = self.get(item.id)
            if current.status in WAIT_EXIT_STATUSES:
                # The reply was delivered to us synchronously here, so ack
                # the item now. Otherwise it sits in awaiting_pickup and the
                # human sees "waiting for agent pickup" even though we
                # already have the answer.
                if current.status == "awaiting_pickup":
                    current = self.acknowledge(item.id)
                return current

        raise TimeoutError(
            f"Item {item.id} was not resolved within {timeout_seconds} seconds"
        )

    def check_pending(self, agent_id: str | None = None) -> list[ItemResponse]:
        """Surface items that need this agent's attention.

        Combines two sources:
        1. Server-side pickup queue — items in awaiting_pickup for this agent
           (works cross-platform; returns items even if this machine didn't
           create them).
        2. Local pending file — items this SDK instance created, in case any
           still-open items from prior sessions were missed above.

        Results are deduplicated by item id.
        """
        results_by_id: dict[str, ItemResponse] = {}

        # 1. Server-side queue (primary source, cross-platform)
        try:
            for item in self.pickup_queue(agent_id=agent_id):
                results_by_id[item.id] = item
        except httpx.HTTPStatusError as e:
            # Auth issues or server errors shouldn't block the local fallback.
            logger.warning(f"pickup_queue failed ({e}); falling back to local pending file")

        # 2. Local pending file (back-compat + catches items the agent
        # created but that aren't yet awaiting_pickup).
        for entry in list_pending():
            if entry["item_id"] in results_by_id:
                continue
            try:
                item = self.get(entry["item_id"])
                results_by_id[item.id] = item
            except httpx.HTTPStatusError:
                remove_pending(entry["item_id"])
                logger.warning(f"Pending item {entry['item_id']} not found, removed")

        return list(results_by_id.values())

    def list(self, status: str | None = None, limit: int = 100) -> list[ItemResponse]:
        params = {"limit": limit}
        if status:
            params["status"] = status
        resp = httpx.get(
            f"{self.base_url}/api/v1/items",
            params=params,
            headers=self._headers,
        )
        resp.raise_for_status()
        return [self._parse_item(d) for d in resp.json()]

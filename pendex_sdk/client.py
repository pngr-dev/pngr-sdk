import logging
import time
from dataclasses import dataclass, field

import httpx

from pendex_sdk.pending import add_pending, list_pending, remove_pending
from pendex_sdk.types import ActionType, Priority

logger = logging.getLogger(__name__)

RESOLVED_STATUSES = {"resolved", "dismissed", "auto_resolved", "responded"}


@dataclass
class ItemResponse:
    id: str
    type: str
    title: str
    status: str
    priority: str
    action: str | None = None
    message: str | None = None
    raw: dict = field(repr=False, default_factory=dict)


class Pendex:
    def __init__(self, api_key: str, base_url: str = "http://localhost:8000"):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._headers = {"X-API-Key": api_key}

    def create(
        self,
        type: ActionType,
        title: str,
        body: str = "",
        context: dict | None = None,
        actions: list[str] | None = None,
        priority: Priority = Priority.MEDIUM,
        escalate_after_minutes: int | None = None,
    ) -> ItemResponse:
        payload = {
            "type": type.value,
            "title": title,
            "body": body,
            "context": context or {},
            "actions": actions or [],
            "priority": priority.value,
        }
        if escalate_after_minutes is not None:
            payload["escalate_after_minutes"] = escalate_after_minutes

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
        append_body: str | None = None,
        priority: Priority | None = None,
    ) -> ItemResponse:
        payload = {}
        if append_body:
            payload["append_body"] = append_body
        if priority:
            payload["priority"] = priority.value

        resp = httpx.patch(
            f"{self.base_url}/api/v1/items/{item_id}",
            json=payload,
            headers=self._headers,
        )
        resp.raise_for_status()
        return self._parse_item(resp.json())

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
            raw=data,
        )

    def get(self, item_id: str) -> ItemResponse:
        resp = httpx.get(
            f"{self.base_url}/api/v1/items/{item_id}",
            headers=self._headers,
        )
        resp.raise_for_status()
        item = self._parse_item(resp.json())
        if item.status in RESOLVED_STATUSES:
            remove_pending(item.id)
        return item

    def create_and_wait(
        self,
        type: ActionType,
        title: str,
        body: str = "",
        context: dict | None = None,
        actions: list[str] | None = None,
        priority: Priority = Priority.MEDIUM,
        escalate_after_minutes: int | None = None,
        timeout_seconds: int = 300,
        poll_interval: float = 2.0,
    ) -> ItemResponse:
        """Create an item and block until a human responds or timeout is reached.

        Returns the item with action/message populated from the human's response.
        Raises TimeoutError if no response within timeout_seconds.
        """
        item = self.create(
            type=type,
            title=title,
            body=body,
            context=context,
            actions=actions,
            priority=priority,
            escalate_after_minutes=escalate_after_minutes,
        )

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            time.sleep(poll_interval)
            current = self.get(item.id)
            if current.status in RESOLVED_STATUSES:
                return current

        raise TimeoutError(
            f"Item {item.id} was not resolved within {timeout_seconds} seconds"
        )

    def check_pending(self) -> list[ItemResponse]:
        """Check all pending items from previous sessions.

        Returns items that have been resolved since they were created.
        Still-open items remain in the pending list for future checks.
        """
        pending = list_pending()
        results = []
        for entry in pending:
            try:
                item = self.get(entry["item_id"])
                results.append(item)
            except httpx.HTTPStatusError:
                # Item might have been deleted — clean it up
                remove_pending(entry["item_id"])
                logger.warning(f"Pending item {entry['item_id']} not found, removed")
        return results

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

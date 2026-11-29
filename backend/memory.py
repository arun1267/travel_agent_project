"""Short-term memory for the travel agent."""

from __future__ import annotations

import json
import os
from typing import Any

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry


class TravelMemory:
    """Stores conversation messages and structured tool results per session."""

    # Set up storage and choose how long chat data lasts.
    def __init__(
        self,
        redis_url: str | None = None,
        prefix: str = "travel",
        ttl_seconds: int = 60 * 60 * 6,  # 6 hours
        *,
        client=None,
    ):
        url = redis_url or os.getenv("REDIS_URL") or "redis://localhost:6379/0"
        self.client = client if client is not None else redis.from_url(
            url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1,
            retry=Retry(NoBackoff(), 0),
        )
        self.prefix = prefix
        self.ttl = ttl_seconds

    # ------------------------------------------------------------------
    # Key helpers
    # ------------------------------------------------------------------

    # Build a key for one type of data in a session.
    def _key(self, session_id: str, name: str) -> str:
        return f"{self.prefix}:{session_id}:{name}"

    # Extend the expiry time of this session's stored data.
    def _touch(self, session_id: str) -> None:
        """Refresh TTL on all keys for this session."""
        for name in (
            "messages",
            "last_flights",
            "last_hotels",
            "last_attractions",
            "last_restaurants",
            "budget_inputs",
            "meta",
        ):
            key = self._key(session_id, name)
            self.client.expire(key, self.ttl)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    # Load this session's saved chat messages.
    def get_messages(self, session_id: str) -> list[dict[str, str]]:
        raw = self.client.get(self._key(session_id, "messages"))
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    # Save the supplied conversation history.
    def save_messages(self, session_id: str, messages: list[dict[str, str]]) -> None:
        self.client.set(
            self._key(session_id, "messages"),
            json.dumps(messages, ensure_ascii=False),
            ex=self.ttl,
        )
        self._touch(session_id)

    # Add one message to the saved conversation.
    def append_message(self, session_id: str, role: str, content: str) -> None:
        messages = self.get_messages(session_id)
        messages.append({"role": role, "content": content})
        self.save_messages(session_id, messages)

    # ------------------------------------------------------------------
    # Structured tool results
    # ------------------------------------------------------------------

    # Save a tool's latest result for follow-up questions.
    def save_tool_result(
        self, session_id: str, tool_name: str, result: dict[str, Any]
    ) -> None:
        mapping = {
            "search_flights": "last_flights",
            "search_hotels": "last_hotels",
            "search_attractions": "last_attractions",
            "search_restaurants": "last_restaurants",
        }
        name = mapping.get(tool_name)
        if not name:
            return
        self.client.set(
            self._key(session_id, name),
            json.dumps(result, ensure_ascii=False),
            ex=self.ttl,
        )
        self._touch(session_id)

    # Read the latest saved result for one tool.
    def get_tool_result(self, session_id: str, tool_name: str) -> dict[str, Any] | None:
        mapping = {
            "search_flights": "last_flights",
            "search_hotels": "last_hotels",
            "search_attractions": "last_attractions",
            "search_restaurants": "last_restaurants",
        }
        name = mapping.get(tool_name)
        if not name:
            return None
        raw = self.client.get(self._key(session_id, name))
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    # Collect the session's stored travel results.
    def get_all_tool_results(self, session_id: str) -> dict[str, Any]:
        """Return all stored structured results for this session."""
        return {
            "flights": self.get_tool_result(session_id, "search_flights"),
            "hotels": self.get_tool_result(session_id, "search_hotels"),
            "attractions": self.get_tool_result(session_id, "search_attractions"),
            "restaurants": self.get_tool_result(session_id, "search_restaurants"),
        }

    # Save the trip inputs needed to recalculate a budget on follow-ups.
    def save_budget_inputs(self, session_id: str, budget_inputs: dict[str, Any]) -> None:
        self.client.set(
            self._key(session_id, "budget_inputs"),
            json.dumps(budget_inputs, ensure_ascii=False),
            ex=self.ttl,
        )
        self._touch(session_id)

    # Load the last known trip inputs for a follow-up budget calculation.
    def get_budget_inputs(self, session_id: str) -> dict[str, Any] | None:
        raw = self.client.get(self._key(session_id, "budget_inputs"))
        if not raw:
            return None
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    # Delete the messages and results saved for this session.
    def clear_session(self, session_id: str) -> None:
        keys = [
            self._key(session_id, name)
            for name in (
                "messages",
                "last_flights",
                "last_hotels",
                "last_attractions",
                "last_restaurants",
                "budget_inputs",
                "meta",
            )
        ]
        if keys:
            self.client.delete(*keys)

    # Check whether the storage service responds.
    def ping(self) -> bool:
        try:
            return bool(self.client.ping())
        except Exception:
            return False

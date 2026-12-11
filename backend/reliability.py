"""Shared search cache and per-provider admission control."""
from contextlib import contextmanager
import hashlib
import json
import os
from threading import BoundedSemaphore, Lock
import time

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from log import record_cache_lookup


def chat_concurrency():
    return int(os.getenv("TRAVEL_CHAT_CONCURRENCY", "8"))


class SearchUnavailable(RuntimeError):
    """The provider cannot currently serve this request."""


class ProviderGate:
    """Bound in-flight operations and admit one probe after a cooldown."""

    # Set up the provider's concurrent request limit and failure cooldown.
    def __init__(self, limit, threshold=3, cooldown=30, clock=time.monotonic):
        self.slots = BoundedSemaphore(limit)
        self.lock = Lock()
        self.threshold = threshold
        self.cooldown = cooldown
        self.clock = clock
        self.failures = 0
        self.retry_at = None
        self.generation = 0

    # Reserve a request slot, apply the failure cooldown, and release the slot after the call.
    @contextmanager
    def enter(self):
        if not self.slots.acquire(blocking=False):
            raise SearchUnavailable("The provider is busy. Please try again shortly.")
        try:
            with self.lock:
                probe = self.retry_at is not None
                if probe:
                    if self.clock() < self.retry_at:
                        raise SearchUnavailable("The provider is temporarily unavailable.")
                    self.retry_at = float("inf")
                generation = self.generation
            try:
                yield
            except Exception:
                with self.lock:
                    if generation == self.generation:
                        self.failures += 1
                        if probe or self.failures >= self.threshold:
                            self.retry_at = self.clock() + self.cooldown
                            self.generation += 1
                raise
            else:
                with self.lock:
                    if generation == self.generation:
                        self.failures = 0
                        self.retry_at = None
        finally:
            self.slots.release()


class SearchCache:
    TTL = {"flights": 300, "hotels": 900, "places": 3600, "geocode": 86400}

    # Connect the search cache to Redis with short timeouts.
    def __init__(self):
        self.client = redis.from_url(
            os.getenv("REDIS_URL") or "redis://localhost:6379/0",
            socket_connect_timeout=0.25, socket_timeout=0.25,
            retry=Retry(NoBackoff(), 0),
        )

    # Reuse a valid cached result or run the supplied provider call and cache its result.
    def fetch(self, operation, parameters, load, expected_type):
        encoded = json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode()
        key = f"travel:search:v1:{operation}:{hashlib.sha256(encoded).hexdigest()}"
        try:
            raw = self.client.get(key)
            if raw is not None:
                value = json.loads(raw)
                if isinstance(value, expected_type):
                    record_cache_lookup(operation, "hit")
                    return value
                record_cache_lookup(operation, "error")
            else:
                record_cache_lookup(operation, "miss")
        except (redis.RedisError, ValueError, UnicodeError):
            record_cache_lookup(operation, "error")
        value = load()
        try:
            self.client.set(key, json.dumps(value), ex=self.TTL[operation])
        except redis.RedisError:
            pass
        return value

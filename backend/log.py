"""Structured, request-correlated telemetry for the travel agent."""

from __future__ import annotations

import json
import logging
import os
import sys
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from threading import Lock
from time import perf_counter
from uuid import uuid4


# Set up the logger used by the travel backend.
def setup_logger(name: str = "travel_agent", level: int = logging.INFO) -> logging.Logger:
    """Create a logger that prints clear step-by-step messages."""
    logger = logging.getLogger(name)

    # Reuse an existing handler if the logger is already configured.
    if logger.handlers:
        return logger

    logger.setLevel(level)
    logger.propagate = False

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)

    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)

    return logger


# Shared logger instance
logger = setup_logger()


@dataclass
class RequestMetrics:
    request_id: str = field(default_factory=lambda: uuid4().hex)
    outcome: str | None = None
    http: dict[str, str | int | bool | None] = field(default_factory=dict)
    attempts: Counter = field(default_factory=Counter)
    failures: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)
    input_tokens: int = 0
    output_tokens: int = 0
    usage_responses: int = 0
    cache_outcomes: dict[str, Counter] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock, repr=False)


request_metrics: ContextVar[RequestMetrics | None] = ContextVar("request_metrics", default=None)


# Write a timestamped event with the supplied details.
def log_event(event: str, **fields) -> None:
    """Emit only operational metadata supplied explicitly by callers."""
    metrics = request_metrics.get()
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event}
    if metrics:
        record["request_id"] = metrics.request_id
    logger.info(json.dumps({**record, **fields}))


# Read a nonnegative USD rate from the environment.
def _configured_rate(name: str) -> float | None:
    try:
        rate = float(os.getenv(name, ""))
    except ValueError:
        return None
    return rate if isfinite(rate) and rate >= 0 else None


# Collect measurements for one request and log its summary.
@contextmanager
def track_request():
    active = request_metrics.get()
    if active is not None:
        yield active
        return

    metrics = RequestMetrics()
    token = request_metrics.set(metrics)
    start = perf_counter()
    try:
        yield metrics
    finally:
        try:
            input_rate = _configured_rate("BEDROCK_INPUT_USD_PER_MILLION")
            output_rate = _configured_rate("BEDROCK_OUTPUT_USD_PER_MILLION")
            estimate = None
            if metrics.usage_responses and input_rate is not None and output_rate is not None:
                estimate = (metrics.input_tokens * input_rate + metrics.output_tokens * output_rate) / 1_000_000
            provider_attempts = {}
            provider_costs = {}
            for provider, setting in (
                ("Apify", "APIFY_USD_PER_ATTEMPT"),
                ("SerpApi", "SERPAPI_USD_PER_ATTEMPT"),
                ("Geoapify", "GEOAPIFY_USD_PER_ATTEMPT"),
            ):
                count = metrics.attempts[provider]
                if count:
                    provider_attempts[provider] = count
                    rate = _configured_rate(setting)
                    provider_costs[provider] = count * rate if rate is not None else None
            provider_total = None if None in provider_costs.values() else sum(provider_costs.values())
            known_costs = [cost for cost in (estimate, *provider_costs.values()) if cost is not None]
            cost_complete = (
                provider_total is not None
                and metrics.usage_responses == metrics.attempts["bedrock"]
                and (not metrics.attempts["bedrock"] or estimate is not None)
            )
            total = sum(known_costs) if known_costs or cost_complete else None

            cache = {}
            for operation, counts in metrics.cache_outcomes.items():
                lookups = sum(counts.values())
                cache[operation] = {
                    "hits": counts["hit"], "misses": counts["miss"], "errors": counts["error"],
                    "hit_rate": counts["hit"] / lookups, "miss_rate": counts["miss"] / lookups,
                }

            log_event(
                "request_completed",
                outcome=metrics.outcome or "error",
                **metrics.http,
                duration_ms=round((perf_counter() - start) * 1000, 2),
                llm_calls=metrics.attempts["bedrock"],
                llm_usage_responses=metrics.usage_responses,
                input_tokens=metrics.input_tokens,
                output_tokens=metrics.output_tokens,
                estimated_cost_usd=estimate,
                estimated_request_cost_usd=total,
                cost_estimate_complete=cost_complete,
                total_tokens=metrics.input_tokens + metrics.output_tokens,
                external_api_attempts=provider_attempts,
                external_api_cost_usd=provider_costs,
                estimated_external_api_cost_usd=provider_total,
                cache=cache,
                attempts=dict(metrics.attempts),
                failures=dict(metrics.failures),
                failure_rates={name: metrics.failures[name] / count for name, count in metrics.attempts.items()},
                error_counts=dict(metrics.errors),
            )
        finally:
            request_metrics.reset(token)


class RequestTelemetryMiddleware:
    """Measure HTTP processing through the final response body send."""

    # Keep the wrapped ASGI app so requests can be passed through to it.
    def __init__(self, app):
        self.app = app

    # Measure HTTP requests and capture their response status for the request log.
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        with track_request() as metrics:
            status = None

            # Capture the status from the response start message before forwarding it.
            async def send_response(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                await send(message)

            completed = False
            try:
                await self.app(scope, receive, send_response)
                completed = True
            finally:
                route = scope.get("route")
                effective_status = status if status is not None else 500
                failed = not completed or effective_status >= 400
                metrics.http.update(
                    method=scope["method"],
                    route=getattr(route, "path", None),
                    status_code=effective_status,
                    http_failed=failed,
                )
                if failed:
                    metrics.outcome = "error"
                elif metrics.outcome is None:
                    metrics.outcome = "success"


# Record a cache lookup outcome and update the current request metrics.
def record_cache_lookup(operation: str, outcome: str) -> None:
    metrics = request_metrics.get()
    if metrics is not None:
        with metrics.lock:
            metrics.cache_outcomes.setdefault(operation, Counter())[outcome] += 1
    log_event("cache_lookup", operation=operation, outcome=outcome)


# Measure one service operation and record its outcome.
@contextmanager
def track_operation(event: str, service: str, **fields):
    start = perf_counter()
    metrics = request_metrics.get()
    if metrics:
        with metrics.lock:
            metrics.attempts[service] += 1
    details = {"outcome": "success"}
    try:
        yield details
    except Exception as error:
        category = type(error).__name__
        details.update(outcome="error", error_type=category)
        if metrics:
            with metrics.lock:
                metrics.failures[service] += 1
                metrics.errors[f"{service}.{details.get('error_code', category)}"] += 1
        raise
    finally:
        log_event(event, service=service, duration_ms=round((perf_counter() - start) * 1000, 2), **fields, **details)


# Record how many tokens the model used.
def record_bedrock_usage(response: dict, details: dict) -> None:
    usage = response.get("usage") or {}
    input_tokens = usage.get("inputTokens")
    output_tokens = usage.get("outputTokens")
    if not isinstance(input_tokens, int) or not isinstance(output_tokens, int):
        return
    details.update(input_tokens=input_tokens, output_tokens=output_tokens, total_tokens=input_tokens + output_tokens)
    metrics = request_metrics.get()
    if metrics:
        with metrics.lock:
            metrics.input_tokens += input_tokens
            metrics.output_tokens += output_tokens
            metrics.usage_responses += 1

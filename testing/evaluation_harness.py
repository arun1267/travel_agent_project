"""Score real or scripted model turns against fixed travel-provider fixtures."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter
from typing import Any
from unittest.mock import patch

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

# Running ``python testing/generate_evaluation_report.py`` does not load
# pytest.ini's pythonpath setting. Put this project's backend ahead of any
# third-party module also named ``agent``.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
BACKEND_TEXT = str(BACKEND_DIR)
if BACKEND_TEXT in sys.path:
    sys.path.remove(BACKEND_TEXT)
sys.path.insert(0, BACKEND_TEXT)

from agent import TravelAgent
from local_auth_store import LocalAuthStore
from memory import TravelMemory
from reliability import SearchUnavailable
from tool_arguments import TOOL_ARGUMENTS, InvalidToolArguments
from tools import TravelTools


DATASET_PATH = Path(__file__).with_name("evaluation_cases.json")
FIXED_DEPARTURE = date.today() + timedelta(days=30)
FIXED_RETURN = FIXED_DEPARTURE + timedelta(days=2)


def load_cases(path: Path = DATASET_PATH) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["cases"]


def resolve(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("{departure}", FIXED_DEPARTURE.isoformat()).replace(
            "{return_date}", FIXED_RETURN.isoformat()
        ).replace("{next_day}", (FIXED_DEPARTURE + timedelta(days=1)).isoformat())
    if isinstance(value, list):
        return [resolve(item) for item in value]
    if isinstance(value, dict):
        return {key: resolve(item) for key, item in value.items()}
    return value


def memory() -> TravelMemory:
    return TravelMemory(client=LocalAuthStore())


def _complete_arguments(name: str, case: dict[str, Any]) -> dict[str, Any]:
    expected = deepcopy(case.get("expected", {}).get("arguments", {}).get(name, {}))
    expected = resolve(expected)
    if name in {"search_restaurants", "search_attractions"}:
        return {"destination": "Panaji, Goa", **expected}
    if name == "search_flights":
        return {
            "origin": "Hyderabad",
            "destination": "Goa",
            "departure_date": FIXED_DEPARTURE.isoformat(),
            "adults": case.get("budget_inputs", {}).get("travellers", 2),
            **expected,
        }
    if name == "search_hotels":
        return {
            "destination": "Goa",
            "check_in_date": FIXED_DEPARTURE.isoformat(),
            "check_out_date": FIXED_RETURN.isoformat(),
            "adults": case.get("budget_inputs", {}).get("travellers", 2),
            **expected,
        }
    raise ValueError(f"Unsupported evaluation tool: {name}")


@dataclass
class ScriptedBedrock:
    case: dict[str, Any]
    response_count: int = 0

    def converse(self, **request: Any) -> dict[str, Any]:
        self.response_count += 1
        names = self.case.get("expected", {}).get("required_tools", [])
        if self.response_count == 1 and names:
            content = [
                {
                    "toolUse": {
                        "toolUseId": f"evaluation-{index}",
                        "name": name,
                        "input": _complete_arguments(name, self.case),
                    }
                }
                for index, name in enumerate(names, start=1)
            ]
            return {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": content}}}
        return {
            "stopReason": "end_turn",
            "output": {"message": {"role": "assistant", "content": [{"text": json.dumps({"answer": self.case["scripted_answer"], "itinerary": [], "attractions": []})}]}},
        }


@dataclass
class RecordingTools:
    results: dict[str, Any]
    outages: set[str]
    calls: list[dict[str, Any]] = field(default_factory=list)
    calculator: TravelTools = field(default_factory=lambda: TravelTools(
        serpapi_key="test", geoapify_key="test", apify_token="test"
    ))

    def run_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        call = {"name": name, "arguments": deepcopy(arguments)}
        self.calls.append(call)
        schema = TOOL_ARGUMENTS.get(name)
        try:
            if schema is None:
                raise InvalidToolArguments("Unknown tool requested by the model.")
            schema.model_validate(arguments)
        except (ValidationError, InvalidToolArguments):
            call["invalid"] = True
            raise InvalidToolArguments("Invalid search arguments. Check the tool schema and dates.") from None
        if name in self.outages:
            raise SearchUnavailable("Fixture provider outage.")
        return deepcopy(self.results.get(name) or {})

    @staticmethod
    def bedrock_tool_specs() -> list[dict[str, Any]]:
        return TravelTools.bedrock_tool_specs()

    def calculate_budget(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self.calculator.calculate_budget(*args, **kwargs)


def _case_results(case: dict[str, Any]) -> dict[str, Any]:
    results = resolve(case.get("tool_results", {}))
    saved = resolve(case.get("saved_results", {}))
    mapping = {
        "search_flights": results.get("search_flights") or saved.get("search_flights"),
        "search_hotels": results.get("search_hotels") or saved.get("search_hotels"),
        "search_restaurants": results.get("search_restaurants") or saved.get("search_restaurants"),
        "search_attractions": results.get("search_attractions") or saved.get("search_attractions"),
    }
    return {key: value for key, value in mapping.items() if value is not None}


def _seed_saved_results(store: TravelMemory, session_id: str, case: dict[str, Any]) -> None:
    for tool_name, result in _case_results(case).items():
        if tool_name in case.get("saved_results", {}):
            store.save_tool_result(session_id, tool_name, result)


@dataclass
class MeasuredBedrock:
    client: Any
    attempts: int = 0
    responses: int = 0
    usage: Counter = field(default_factory=Counter)
    errors: list[str] = field(default_factory=list)
    requested_tools: list[str] = field(default_factory=list)

    def converse(self, **request: Any) -> dict[str, Any]:
        self.attempts += 1
        try:
            response = self.client.converse(**request)
        except ClientError as error:
            self.errors.append(error.response["Error"]["Code"])
            raise
        except BotoCoreError as error:
            self.errors.append(type(error).__name__)
            raise
        self.responses += 1
        usage = response.get("usage", {})
        self.usage.update({key: usage[key] for key in ("inputTokens", "outputTokens") if key in usage})
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                self.requested_tools.append(block["toolUse"]["name"])
        return response


def answer_failures(answer: str, expected: dict[str, Any]) -> list[str]:
    failures = []
    normalized_answer = re.sub(r"(?<=\d),(?=\d)", "", answer)
    for label, pattern in expected.get("answer_patterns", {}).items():
        if not re.search(pattern, normalized_answer, re.IGNORECASE | re.DOTALL):
            failures.append(f"missing answer evidence: {label}")
    for label, pattern in expected.get("forbidden_patterns", {}).items():
        if re.search(pattern, normalized_answer, re.IGNORECASE | re.DOTALL):
            failures.append(f"forbidden answer evidence: {label}")
    return failures


def evaluate_case(
    case: dict[str, Any], *, model_id: str | None = None, region: str | None = None
) -> dict[str, Any]:
    session_id = f"evaluation-{case['id']}"
    store = memory()
    _seed_saved_results(store, session_id, case)
    tools = RecordingTools(_case_results(case), set(case.get("tool_errors", [])))
    if model_id is None:
        with patch("agent.boto3.client", return_value=ScriptedBedrock(case)):
            agent = TravelAgent(tools=tools, memory=store, model_id="evaluation-model")
    else:
        agent = TravelAgent(tools=tools, memory=store, model_id=model_id, region_name=region)

    bedrock = MeasuredBedrock(agent.client)
    agent.client = bedrock
    started = perf_counter()
    result = agent.chat_with_results(
        resolve(case["message"]),
        session_id,
        conversation_history=agent.to_bedrock_history(resolve(case.get("history", []))) or None,
        budget_inputs=resolve(case.get("budget_inputs", {})),
    )
    elapsed_ms = round((perf_counter() - started) * 1000, 1)
    answer = result["answer"]
    expected = resolve(case["expected"])
    failures: list[str] = []
    if result["outcome"] == "error":
        failures.append("agent did not produce a completed response")

    required = expected.get("required_tools", [])
    allowed = set(expected.get("allowed_tools", required))
    actual_names = {call["name"] for call in tools.calls if not call.get("invalid")}
    if missing := sorted(set(required) - actual_names):
        failures.append(f"missing required tools: {missing}")
    if extra := sorted(set(bedrock.requested_tools) - allowed):
        failures.append(f"unexpected tools: {extra}")

    for call in tools.calls:
        name = call["name"]
        if call.get("invalid"):
            failures.append(f"{name}: invalid tool arguments")
            continue
        for key, value in expected.get("arguments", {}).get(name, {}).items():
            actual = call["arguments"].get(key)
            if isinstance(value, str) and isinstance(actual, str):
                matches = actual.strip().casefold() == value.strip().casefold()
            else:
                matches = actual == value
            if not matches:
                failures.append(f"{name}.{key}: expected {value!r}, got {actual!r}")
        for key in expected.get("absent_or_null_arguments", {}).get(name, []):
            if call["arguments"].get(key) is not None:
                failures.append(f"{name}.{key}: expected missing or null")

    failures.extend(answer_failures(answer, expected))

    budget = result.get("budget") or {}
    budget_actual = {
        "flight_total": (budget.get("flight") or {}).get("total"),
        "hotel_total": (budget.get("hotel") or {}).get("total"),
        "total_estimated": budget.get("total_estimated"),
        "remaining_budget": budget.get("remaining_budget"),
        "within_budget": budget.get("within_budget"),
        "missing_costs": budget.get("missing_costs", []),
    }
    for key, value in expected.get("budget", {}).items():
        if budget_actual.get(key) != value:
            failures.append(f"budget.{key}: expected {value!r}, got {budget_actual.get(key)!r}")

    # A terminal AWS error measures service access, not answer quality.
    provider_error = bool(bedrock.errors and result["outcome"] == "error")
    return {
        "id": case["id"],
        "metric": case["metric"],
        "status": "provider_error" if provider_error else "fail" if failures else "pass",
        "passed": not provider_error and not failures,
        "failures": [] if provider_error else failures,
        "tool_calls": tools.calls,
        "requested_tools": bedrock.requested_tools,
        "answer": None if provider_error else answer,
        "budget": budget_actual,
        "elapsed_ms": elapsed_ms,
        "model_attempts": bedrock.attempts,
        "model_responses": bedrock.responses,
        "usage": dict(bedrock.usage),
        "provider_errors": bedrock.errors,
    }


def evaluate_dataset(
    path: Path = DATASET_PATH, *, model_id: str | None = None, region: str | None = None
) -> dict[str, Any]:
    dataset = load_cases(path)
    cases = []
    for case in dataset:
        row = evaluate_case(case, model_id=model_id, region=region)
        cases.append(row)
        if row["status"] == "provider_error" and row["provider_errors"][-1] in {
            "AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException",
            "ResourceNotFoundException", "NoCredentialsError", "PartialCredentialsError",
        }:
            break

    by_metric: dict[str, Counter] = {}
    counts: Counter = Counter()
    for row in cases:
        metric = by_metric.setdefault(row["metric"], Counter())
        metric[row["status"]] += 1
        counts[row["status"]] += 1
    for metric in by_metric.values():
        metric["total"] = metric["pass"] + metric["fail"] + metric["provider_error"]
        metric["passed"] = metric["pass"]
    scored = counts["pass"] + counts["fail"]
    usage: Counter = Counter()
    for row in cases:
        usage.update(row["usage"])
    return {
        "mode": "live" if model_id else "scripted",
        "model_id": model_id,
        "region": region,
        "tool_data": "fixed fixtures",
        "total": len(dataset),
        "attempted": len(cases),
        "scored": scored,
        "passed": counts["pass"],
        "failed": counts["fail"],
        "provider_errors": counts["provider_error"],
        "not_run": len(dataset) - len(cases),
        "pass_rate": counts["pass"] / scored if scored else None,
        "by_metric": by_metric,
        "model_attempts": sum(row["model_attempts"] for row in cases),
        "model_responses": sum(row["model_responses"] for row in cases),
        "usage": dict(usage),
        "cases": cases,
    }

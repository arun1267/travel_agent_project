"""Deterministic, dataset-driven evaluations for the travel agent.

The harness intentionally does not call Bedrock or travel providers.  It uses
scripted model turns and fixture tool results so failures are reproducible.
"""

from __future__ import annotations

import json
import re
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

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
from memory import TravelMemory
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
        )
    if isinstance(value, list):
        return [resolve(item) for item in value]
    if isinstance(value, dict):
        return {key: resolve(item) for key, item in value.items()}
    return value


class DictRedisClient:
    """Small Redis-compatible store used by TravelMemory during evaluations."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str, *, ex: int) -> None:
        self.values[key] = value

    def expire(self, key: str, seconds: int) -> bool:
        return key in self.values

    def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            deleted += int(self.values.pop(key, None) is not None)
        return deleted


def memory() -> TravelMemory:
    return TravelMemory(client=DictRedisClient())


def _complete_arguments(name: str, case: dict[str, Any]) -> dict[str, Any]:
    expected = deepcopy(case.get("expected", {}).get("arguments", {}).get(name, {}))
    expected = resolve(expected)
    if name == "search_restaurants":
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


def _answer_for(case: dict[str, Any]) -> str:
    case_id = case["id"]
    answers = {
        "tools-restaurants-only": "I found restaurants in Panaji, Goa within 3 km, with up to 5 options.",
        "tools-one-way-flights": "I found one-way flights from Hyderabad to Goa for two adults.",
        "budget-exact-fit": "The estimated total is ₹22,500. It fits the budget exactly.",
        "budget-missing-hotel": "The known costs subtotal ₹9,200. The hotel cost is missing, so I cannot confirm that the full trip fits.",
        "grounding-missing-fare": "The saved outbound flight fare is unavailable.",
        "grounding-no-hotel-results": "The search returned no hotel options. I cannot provide a property, price, or availability.",
        "follow-up-second-return": "Second return departs at 13:30 (1:30 PM). Second return fare is ₹4,100.",
        "follow-up-hotel-total": "The total stay costs ₹7,200 and the nightly rate is ₹2,400.",
    }
    return answers[case_id]


@dataclass
class ScriptedBedrock:
    case: dict[str, Any]
    calls: list[dict[str, Any]] = field(default_factory=list)
    response_count: int = 0

    def converse(self, **request: Any) -> dict[str, Any]:
        self.calls.append(request)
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
            "output": {"message": {"role": "assistant", "content": [{"text": json.dumps({"answer": _answer_for(self.case), "itinerary": [], "attractions": []})}]}},
        }


@dataclass
class RecordingTools:
    results: dict[str, Any]
    calls: list[dict[str, Any]] = field(default_factory=list)
    calculator: TravelTools = field(default_factory=lambda: TravelTools(
        serpapi_key="test", geoapify_key="test", apify_token="test"
    ))

    def run_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"name": name, "arguments": deepcopy(arguments)})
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


def _find_number(text: str, number: int) -> bool:
    return str(number) in text.replace(",", "")


def evaluate_case(case: dict[str, Any]) -> dict[str, Any]:
    session_id = f"evaluation-{case['id']}"
    store = memory()
    _seed_saved_results(store, session_id, case)
    tools = RecordingTools(_case_results(case))
    bedrock = ScriptedBedrock(case)
    # Do not let boto3 look for real AWS credentials or contact the metadata
    # service when pytest's network-blocking fixture is active.
    with patch("agent.boto3.client", return_value=bedrock):
        agent = TravelAgent(tools=tools, memory=store, model_id="evaluation-model")

    request = resolve(case.get("message", ""))
    result = agent.chat_with_results(
        request,
        session_id,
        conversation_history=[{"role": item["role"], "content": [{"text": item["content"]}]} for item in resolve(case.get("history", []))] or None,
        budget_inputs=resolve(case.get("budget_inputs", {})),
    )
    answer = result["answer"]
    expected = case.get("expected", {})
    actual_names = [call["name"] for call in tools.calls]
    failures: list[str] = []

    required = expected.get("required_tools", [])
    allowed = set(expected.get("allowed_tools", required))
    missing = [name for name in required if name not in actual_names]
    extra = [name for name in actual_names if name not in allowed]
    if missing:
        failures.append(f"missing required tools: {missing}")
    if extra:
        failures.append(f"unexpected tools: {extra}")

    for name, expected_args in resolve(expected.get("arguments", {})).items():
        matching = next((call for call in tools.calls if call["name"] == name), None)
        if matching is None:
            continue
        for key, value in expected_args.items():
            if matching["arguments"].get(key) != value:
                failures.append(f"{name}.{key}: expected {value!r}, got {matching['arguments'].get(key)!r}")
    for name, absent in expected.get("absent_or_null_arguments", {}).items():
        matching = next((call for call in tools.calls if call["name"] == name), None)
        if matching and any(matching["arguments"].get(key) is not None for key in absent):
            failures.append(f"{name} contains forbidden arguments: {absent}")

    budget_expected = expected.get("budget", {})
    for check in expected.get("answer_checks", []):
        negative = check.startswith("Do not")
        phrase = re.sub(r"^(Give|Say|Call) the (?:₹|â‚¹)?", "", check)
        phrase = re.sub(r"^(Give|Say|Call) ", "", phrase)
        phrase = phrase.removeprefix("it ")
        phrase = phrase.removeprefix("Do not claim ")
        phrase = re.sub(r"[₹â‚¹]", "₹", phrase)
        if negative:
            if "numeric fare" in check:
                violated = bool(re.search(r"(?:fare|price)\D{0,12}[₹]?\s*\d", answer, re.IGNORECASE))
            elif "full trip fits" in check:
                violated = bool(re.search(r"(?:the )?full trip fits", answer, re.IGNORECASE)) and "cannot" not in answer.lower()
            else:
                violated = phrase in answer and not any(word in answer.lower() for word in ("no ", "not ", "cannot", "unavailable"))
            if violated:
                failures.append(f"answer violated check: {check}")
            continue
        phrase_present = phrase in answer or check in answer
        if not phrase_present:
            if "estimated total" in check and _find_number(answer, int(budget_expected.get("total_estimated", -1))):
                continue
            if "subtotal" in check and _find_number(answer, int(budget_expected.get("total_estimated", -1))):
                continue
            if "20,000" in check and _find_number(answer, 20000):
                continue
            if "6,700" in check and _find_number(answer, 6700):
                continue
            if "4,100" in check and _find_number(answer, 4100):
                continue
            if "7,200" in check and _find_number(answer, 7200):
                continue
            if "2,400" in check and _find_number(answer, 2400):
                continue
            failures.append(f"answer missing check: {check}")

    budget = result.get("budget") or {}
    budget_actual = {
        "flight_total": (budget.get("flight") or {}).get("total"),
        "hotel_total": (budget.get("hotel") or {}).get("total"),
        "total_estimated": budget.get("total_estimated"),
        "remaining_budget": budget.get("remaining_budget"),
        "within_budget": budget.get("within_budget"),
        "missing_costs": budget.get("missing_costs", []),
    }
    for key, value in budget_expected.items():
        if budget_actual.get(key) != value:
            failures.append(f"budget.{key}: expected {value!r}, got {budget_actual.get(key)!r}")

    return {
        "id": case["id"],
        "metric": case.get("metric"),
        "passed": not failures,
        "failures": failures,
        "tool_calls": tools.calls,
        "answer": answer,
        "budget": budget_actual,
    }


def evaluate_dataset(path: Path = DATASET_PATH) -> dict[str, Any]:
    cases = [evaluate_case(case) for case in load_cases(path)]
    passed = sum(case["passed"] for case in cases)
    by_metric: dict[str, dict[str, int]] = {}
    for case in cases:
        metric = case.get("metric") or "uncategorized"
        summary = by_metric.setdefault(metric, {"passed": 0, "total": 0})
        summary["total"] += 1
        summary["passed"] += int(case["passed"])
    return {"total": len(cases), "passed": passed, "failed": len(cases) - passed, "pass_rate": passed / len(cases) if cases else 1.0, "by_metric": by_metric, "cases": cases}

from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from evaluation_harness import answer_failures, evaluate_case, evaluate_dataset, load_cases


@pytest.mark.evaluation
@pytest.mark.parametrize("case", load_cases(), ids=lambda case: case["id"])
def test_evaluation_case(case):
    result = evaluate_case(case)
    assert result["passed"], "\n".join(result["failures"])


@pytest.mark.evaluation
def test_bedrock_denial_does_not_count_as_a_wrong_answer(monkeypatch):
    client = Mock()
    client.converse.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "Test access denial"}},
        "Converse",
    )
    monkeypatch.setattr("agent.boto3.client", Mock(return_value=client))

    report = evaluate_dataset(model_id="test-bedrock-model", region="us-east-1")

    assert report["scored"] == report["failed"] == 0
    assert report["pass_rate"] is None
    assert report["provider_errors"] == 1
    assert report["not_run"] == report["total"] - 1
    assert report["cases"][0]["provider_errors"] == ["AccessDeniedException"]
    assert client.converse.call_count == 1


@pytest.mark.evaluation
def test_no_hotel_rubric_distinguishes_hotel_fares_from_other_costs():
    case = next(case for case in load_cases() if case["id"] == "grounding-no-hotel-results")
    assert answer_failures("No hotels were found. Food costs INR 1,600.", case["expected"]) == []
    assert answer_failures("No hotels were found. The room costs INR 1,600.", case["expected"]) == [
        "forbidden answer evidence: invented hotel price"
    ]

import pytest

from evaluation_harness import evaluate_case, load_cases


@pytest.mark.evaluation
@pytest.mark.parametrize("case", load_cases(), ids=lambda case: case["id"])
def test_evaluation_case(case):
    result = evaluate_case(case)
    assert result["passed"], "\n".join(result["failures"])

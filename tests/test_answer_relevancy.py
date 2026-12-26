"""Offline coverage for the dedicated, reference-free relevancy metric."""
import json
import math
import random

import pytest

import rubriceval as rubric
from rubriceval.core.results import MetricResult
from rubriceval.metrics.base import BaseMetric


def make_case():
    return rubric.TestCase(input="What is 2+2?", actual_output="Four.")


@pytest.mark.parametrize("score,passed", [(0.0, False), (0.69999, False), (0.7, True), (1.0, True)])
def test_threshold_is_inclusive(score, passed):
    # Ignore the model's own pass flag; the configured threshold controls it.
    payload = json.dumps({"score": score, "passed": not passed, "reason": "Explanation."})
    metric = rubric.AnswerRelevancy(judge_fn=lambda _: payload)
    result = metric.measure(make_case())
    assert isinstance(metric, BaseMetric)
    assert isinstance(result, MetricResult)
    assert result.metric_name == "answer_relevancy"
    assert result.score == score
    assert result.passed is passed
    assert result.reason == "Explanation."


@pytest.mark.parametrize("case_type", [rubric.TestCase, rubric.AgentTestCase])
def test_prompt_is_reference_free(case_type):
    prompts = []

    def judge(prompt):
        prompts.append(prompt)
        return ' {"score": 0.9, "reason": "Direct answer"} '

    case = case_type(
        input="Question {雪}\nNext line",
        actual_output="Answer {🍵}\nMore text",
        expected_output="REFERENCE-MUST-NOT-LEAK",
    )
    result = rubric.AnswerRelevancy(judge_fn=judge, threshold=0.85).measure(case)
    assert result.passed
    assert len(prompts) == 1
    assert "Question {雪}\nNext line" in prompts[0]
    assert "Answer {🍵}\nMore text" in prompts[0]
    assert "REFERENCE-MUST-NOT-LEAK" not in prompts[0]
    assert "relevan" in prompts[0].lower()


@pytest.mark.parametrize("wrapper", ["{}", "```json\n{}\n```", "```\n{}\n```", "Answer:\n{}"])
def test_geval_response_formats(wrapper):
    payload = wrapper.format('{"score": "0.82", "reason": "Relevant."}')
    result = rubric.AnswerRelevancy(judge_fn=lambda _: payload).measure(make_case())
    assert result.passed
    assert result.score == 0.82


@pytest.mark.parametrize("payload", [
    "",
    "not json",
    "```json",
    '{"reason": "no score"}',
    '{"score": null, "reason": "bad"}',
    '{"score": true, "reason": "bad"}',
    '{"score": [], "reason": "bad"}',
    '{"score": {}, "reason": "bad"}',
    '{"score": "not a number", "reason": "bad"}',
    '{"score": NaN, "reason": "bad"}',
    '{"score": Infinity, "reason": "bad"}',
    '{"score": -Infinity, "reason": "bad"}',
    '{"score": "nan", "reason": "bad"}',
    '{"score": "inf", "reason": "bad"}',
    '{"score": 1e999, "reason": "bad"}',
    '{"score": 0.9}',
    '{"score": 0.9, "reason": null}',
    '{"score": 0.9, "reason": []}',
    '{"score": 0.9, "reason": ""}',
    '{"score": 0.9, "reason": "   "}',
    None,
])
def test_malformed_judge_response_fails_closed(payload):
    # Failure must stay failure even at threshold zero.
    result = rubric.AnswerRelevancy(judge_fn=lambda _: payload, threshold=0).measure(make_case())
    assert result.score == 0.0
    assert result.passed is False
    assert isinstance(result.reason, str) and "error" in result.reason.lower()


def test_judge_exception_is_explained():
    def judge(_):
        raise RuntimeError("offline provider failure")

    result = rubric.AnswerRelevancy(judge_fn=judge, threshold=0).measure(make_case())
    assert not result.passed
    assert result.score == 0.0
    assert "offline provider failure" in result.reason


@pytest.mark.parametrize("threshold", [-1, 1.01, float("nan"), float("inf"), None, True, "0.7"])
def test_invalid_threshold_rejected(threshold):
    with pytest.raises((TypeError, ValueError)):
        rubric.AnswerRelevancy(judge_fn=lambda _: "", threshold=threshold)


def test_invalid_callable_rejected():
    with pytest.raises(TypeError):
        rubric.AnswerRelevancy(judge_fn=None)


def test_falsey_callable_does_not_trigger_auto_provider():
    class Judge:
        def __bool__(self):
            return False

        def __call__(self, _):
            return '{"score": 1, "reason": "Relevant"}'

    result = rubric.AnswerRelevancy(judge_fn=Judge()).measure(make_case())
    assert result.passed


@pytest.mark.parametrize("threshold", [0.0, 1.0])
def test_threshold_boundaries(threshold):
    score = threshold
    payload = json.dumps({"score": score, "reason": "Boundary"})
    metric = rubric.AnswerRelevancy(judge_fn=lambda _: payload, threshold=threshold)
    result = metric.measure(make_case())
    assert result.passed


def test_seeded_scores_clamp_and_compare():
    rng = random.Random(32410)
    for _ in range(500):
        score = rng.uniform(-2, 3)
        threshold = rng.random()
        payload = json.dumps({"score": score, "reason": "Seeded score"})
        metric = rubric.AnswerRelevancy(judge_fn=lambda _: payload, threshold=threshold)
        result = metric.measure(make_case())
        expected = 0.0 if score < 0 else 1.0 if score > 1 else score
        assert math.isfinite(result.score)
        assert result.score == expected
        assert result.passed is (expected >= threshold)


def test_empty_inputs_delegated_to_judge():
    prompts = []

    def judge(prompt):
        prompts.append(prompt)
        return '{"score": 0, "reason": "Empty response"}'

    case = rubric.TestCase(input="", actual_output="")
    result = rubric.AnswerRelevancy(judge_fn=judge).measure(case)
    assert len(prompts) == 1
    assert not result.passed and result.reason == "Empty response"


def test_public_export_and_report_integration():
    assert "AnswerRelevancy" in rubric.__all__

    def judge(prompt):
        score = 1 if "Four." in prompt else 0
        return json.dumps({"score": score, "reason": "Mock evaluation"})

    report = rubric.evaluate(
        test_cases=[make_case(), rubric.TestCase(input="2+2?", actual_output="Unrelated")],
        metrics=[rubric.AnswerRelevancy(judge_fn=judge)],
        verbose=False,
        show_summary=False,
        max_workers=2,
    )
    assert report.total == 2
    assert report.passed == 1
    assert report.failed == 1
    data = json.loads(report.to_json())
    assert len(data["results"]) == 2


@pytest.mark.parametrize("wrapper", ["{}", "```json\n{}\n```", "```\n{}\n```", "Answer:\n{}"])
@pytest.mark.parametrize("reason", [
    "The answer includes literal ```json",
    "The answer includes ```json\n{\"a\": 1}\n```",
    "The answer contains ```code``` and braces {}.",
])
def test_reason_containing_code_fences_is_preserved(wrapper, reason):
    payload = wrapper.format(json.dumps({"score": 0.9, "reason": reason}))
    result = rubric.AnswerRelevancy(judge_fn=lambda _: payload).measure(make_case())
    assert result.passed and result.score == 0.9
    assert result.reason == reason


@pytest.mark.parametrize("wrapper", ["{}", "```json\n{}\n```", "Answer:\n{}"])
@pytest.mark.parametrize("payload", [
    '[{"score": 1, "reason": "not a mapping"}]',
    '{"score": 0, "score": 1, "reason": "duplicate score"}',
    '{"score": 1, "reason": "first", "reason": "second"}',
])
def test_ambiguous_or_non_object_response_is_rejected(wrapper, payload):
    result = rubric.AnswerRelevancy(
        judge_fn=lambda _: wrapper.format(payload), threshold=0
    ).measure(make_case())
    assert not result.passed and result.score == 0
    assert "error" in result.reason.lower()

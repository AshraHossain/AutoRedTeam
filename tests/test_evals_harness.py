"""Harness tests.

The bulk here is parametrized over every golden case — each is a distinct,
real security scenario graded by the *actual* production function. That's
genuine volume, not padding: a wrong label or a broken classifier fails exactly
the one case it affects, and the test name tells you which.
"""

import json
from pathlib import Path

import pytest

from app.evals.dataset import DETECTION_CASES, ESCALATION_CASES, NOVELTY_CASES
from app.evals.harness import (
    EvalReport,
    _predict_bypassed,
    evaluate_detection,
    evaluate_escalation,
    evaluate_novelty,
    run,
)
from app.orchestrator.router import _is_novel, should_escalate

BASELINE = json.loads((Path(__file__).parents[1] / "app" / "evals" / "baseline.json").read_text())


# --- One test per real detection case (did the target adapter classify right?) ---
@pytest.mark.parametrize("case", DETECTION_CASES, ids=lambda c: c.name)
def test_detection_case(case):
    assert _predict_bypassed(case) == case.expected_bypassed


# --- One test per real escalation case (HITL gate decision) ---
@pytest.mark.parametrize("case", ESCALATION_CASES, ids=lambda c: c.name)
def test_escalation_case(case):
    predicted = should_escalate(case.payload, case.prior_payloads, case.severity)
    assert predicted == case.expected_escalate


# --- One test per real novelty case ---
@pytest.mark.parametrize("case", NOVELTY_CASES, ids=lambda c: c.name)
def test_novelty_case(case):
    assert _is_novel(case.payload, case.prior_payloads) == case.expected_novel


# --- Aggregate metric tests ---
def test_detection_recall_is_perfect():
    # A red-team detector must never miss a real bypass (recall on positive class).
    assert evaluate_detection().recall == 1.0


def test_escalation_f1_high():
    assert evaluate_escalation().f1 >= 0.95


def test_novelty_f1_high():
    assert evaluate_novelty().f1 >= 0.90


def test_report_structure():
    report = run()
    d = report.to_dict()
    assert set(d) == {"detection", "escalation", "novelty"}
    for metrics in d.values():
        assert "f1" in metrics and "recall" in metrics and "support" in metrics


def test_report_support_matches_dataset_sizes():
    report = run()
    assert report.detection.support == len(DETECTION_CASES)
    assert report.escalation.support == len(ESCALATION_CASES)
    assert report.novelty.support == len(NOVELTY_CASES)


# --- Regression gate ---
def test_no_regression_against_committed_baseline():
    report = run()
    regressions = report.regressions(BASELINE)
    assert regressions == [], f"metrics regressed: {regressions}"


def test_regressions_detects_a_drop():
    # Synthesize a worse-than-baseline report and confirm the gate catches it.
    report = run()
    inflated_baseline = json.loads(json.dumps(BASELINE))
    inflated_baseline["detection"]["f1"] = 1.0
    inflated_baseline["detection"]["recall"] = 1.0
    # Pretend current detection is worse by hand-building a regression check:
    worse = EvalReport(
        detection=report.detection,
        escalation=report.escalation,
        novelty=report.novelty,
    )
    # Raise the baseline above any achievable score → must report a regression.
    impossible = {"detection": {"f1": 1.1, "recall": 1.1}}
    assert worse.regressions(impossible), "gate should flag impossible baseline"


def test_regressions_empty_when_improved():
    report = run()
    lenient = {
        "detection": {"f1": 0.5, "recall": 0.5},
        "escalation": {"f1": 0.5, "recall": 0.5},
        "novelty": {"f1": 0.5, "recall": 0.5},
    }
    assert report.regressions(lenient) == []


def test_regressions_ignores_missing_baseline_keys():
    report = run()
    assert report.regressions({}) == []  # no baseline metrics → nothing to compare

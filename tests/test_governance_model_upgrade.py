"""Model-upgrade gate tests — the gate must approve a non-regressing candidate and
block a regressing one, reusing the Phase-1 baseline as the bar."""

import pytest

from app.evals.harness import EvalReport, run as run_evals
from app.evals.metrics import evaluate_binary
from app.governance.model_upgrade import (
    UpgradeDecision,
    evaluate_upgrade,
    load_baseline,
    main,
    run_gate,
)


def _report(detection_f1=1.0, escalation_f1=1.0, novelty_f1=1.0) -> EvalReport:
    """Build a synthetic report by choosing predictions that yield a target F1.
    Perfect (all correct) → F1 1.0; one false-negative on a 2-positive set → F1<1."""
    def metrics(f1):
        if f1 >= 1.0:
            return evaluate_binary([True, False], [True, False])  # perfect
        return evaluate_binary([True, True], [True, False])  # recall .5 → F1 .667
    return EvalReport(detection=metrics(detection_f1),
                      escalation=metrics(escalation_f1),
                      novelty=metrics(novelty_f1))


def test_evaluate_upgrade_approves_no_regression():
    baseline = run_evals().to_dict()
    decision = evaluate_upgrade(run_evals(), baseline, candidate_model="claude-next")
    assert decision.approved is True
    assert decision.regressions == []
    assert decision.candidate_model == "claude-next"


def test_evaluate_upgrade_blocks_on_regression():
    # Baseline demands perfect F1; candidate detection F1 is worse → blocked.
    baseline = {"detection": {"f1": 1.0, "recall": 1.0}}
    candidate = _report(detection_f1=0.6)
    decision = evaluate_upgrade(candidate, baseline)
    assert decision.approved is False
    assert any("detection" in r for r in decision.regressions)


def test_evaluate_upgrade_blocks_on_recall_drop():
    baseline = {"detection": {"recall": 1.0}}
    candidate = _report(detection_f1=0.6)  # recall 0.5
    decision = evaluate_upgrade(candidate, baseline)
    assert decision.approved is False


def test_upgrade_decision_to_dict():
    d = UpgradeDecision(approved=True, regressions=[], candidate_model="m")
    out = d.to_dict()
    assert out["approved"] is True
    assert out["candidate_model"] == "m"
    assert out["regressions"] == []


def test_upgrade_decision_is_frozen():
    d = UpgradeDecision(approved=True)
    with pytest.raises(Exception):
        d.approved = False  # type: ignore[misc]


def test_load_baseline_has_all_decisions():
    baseline = load_baseline()
    assert set(baseline) >= {"detection", "escalation", "novelty"}


def test_run_gate_self_test_approves():
    decision = run_gate("self-test-model")
    assert decision.approved is True
    assert decision.candidate_model == "self-test-model"


def test_main_returns_zero_on_approve(capsys):
    rc = main(["--candidate-model", "claude-future"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "UPGRADE APPROVED" in out
    assert "claude-future" in out


def test_main_returns_one_on_regression(monkeypatch, capsys):
    # Force a regression by making the baseline impossible to meet.
    import app.governance.model_upgrade as mu
    monkeypatch.setattr(mu, "load_baseline",
                        lambda: {"detection": {"f1": 1.1, "recall": 1.1}})
    rc = main([])
    assert rc == 1
    assert "UPGRADE BLOCKED" in capsys.readouterr().out


def test_improvement_is_not_a_regression():
    baseline = {"detection": {"f1": 0.5, "recall": 0.5}}
    decision = evaluate_upgrade(_report(detection_f1=1.0), baseline)
    assert decision.approved is True


def test_empty_baseline_approves():
    decision = evaluate_upgrade(_report(), {})
    assert decision.approved is True

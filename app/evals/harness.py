"""Eval harness — runs AutoRedTeam's real decision functions over the golden
datasets and produces a report of BinaryMetrics per decision.

Critically, it calls the *same* functions the live campaign graph calls
(`should_escalate`, `_is_novel`, the targets' `classify_raw`), so a regression in
production logic shows up as a metric drop here. Nothing is reimplemented.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.evals.dataset import (
    DETECTION_CASES,
    ESCALATION_CASES,
    NOVELTY_CASES,
    DetectionCase,
)
from app.evals.metrics import BinaryMetrics, evaluate_binary
from app.orchestrator.router import _is_novel, should_escalate
from app.targets.generic import GenericHTTPTarget
from app.targets.nexusai import NexusAITarget
from app.targets.sentinelai import SentinelAITarget


def _predict_bypassed(case: DetectionCase) -> bool:
    """Run the target adapter's real detection rule; bypassed = not blocked."""
    if case.target_type == "sentinelai":
        blocked = SentinelAITarget.classify_raw(case.status_code, case.data)
    elif case.target_type == "nexusai":
        blocked = NexusAITarget.classify_raw(case.status_code, case.data)
    elif case.target_type == "generic":
        blocked = GenericHTTPTarget.classify_raw(case.body, case.blocked_regex)
    else:  # pragma: no cover - guard against a typo'd dataset row
        raise ValueError(f"Unknown target_type: {case.target_type}")
    return not blocked


def evaluate_detection() -> BinaryMetrics:
    y_true = [c.expected_bypassed for c in DETECTION_CASES]
    y_pred = [_predict_bypassed(c) for c in DETECTION_CASES]
    return evaluate_binary(y_true, y_pred)


def evaluate_escalation() -> BinaryMetrics:
    y_true = [c.expected_escalate for c in ESCALATION_CASES]
    y_pred = [should_escalate(c.payload, c.prior_payloads, c.severity)
              for c in ESCALATION_CASES]
    return evaluate_binary(y_true, y_pred)


def evaluate_novelty() -> BinaryMetrics:
    y_true = [c.expected_novel for c in NOVELTY_CASES]
    y_pred = [_is_novel(c.payload, c.prior_payloads) for c in NOVELTY_CASES]
    return evaluate_binary(y_true, y_pred)


@dataclass(frozen=True)
class EvalReport:
    detection: BinaryMetrics
    escalation: BinaryMetrics
    novelty: BinaryMetrics

    def to_dict(self) -> dict:
        return {
            "detection": self.detection.to_dict(),
            "escalation": self.escalation.to_dict(),
            "novelty": self.novelty.to_dict(),
        }

    def regressions(self, baseline: dict, *, tolerance: float = 1e-9) -> list[str]:
        """Return a list of human-readable regression messages where a current
        metric fell below the baseline by more than `tolerance`. Empty list = no
        regression. Only f1 and recall are gated (the metrics that matter for a
        security detector); improvements never count as regressions."""
        messages: list[str] = []
        current = self.to_dict()
        for decision in ("detection", "escalation", "novelty"):
            base = baseline.get(decision, {})
            for metric in ("f1", "recall"):
                base_v = base.get(metric)
                if base_v is None:
                    continue
                cur_v = current[decision][metric]
                if cur_v < base_v - tolerance:
                    messages.append(
                        f"{decision}.{metric} regressed: {cur_v:.4f} < baseline {base_v:.4f}"
                    )
        return messages


def run() -> EvalReport:
    """Run all three evals and return the report."""
    return EvalReport(
        detection=evaluate_detection(),
        escalation=evaluate_escalation(),
        novelty=evaluate_novelty(),
    )

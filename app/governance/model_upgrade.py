"""Model-upgrade regression gate.

Governance requirement: "model upgrade tests." When you swap the attacker LLM
(e.g. claude-sonnet-4-6 -> a newer model) or bump a prompt version, you must prove
the change didn't quietly degrade the system before it ships. This gate compares a
candidate evaluation report against the frozen Phase-1 baseline and blocks the
upgrade if any gated metric (detection/escalation/novelty f1 & recall) regressed.

It deliberately reuses Phase 1's `EvalReport.regressions` — the same ruler that
guards every commit also guards model upgrades. In production the candidate report
is produced by re-running the (model-dependent) evals with the new model against a
labeled set; the mechanism, gate, and CLI live here.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.evals.harness import EvalReport
from app.evals.harness import run as run_evals

BASELINE_PATH = Path(__file__).parents[1] / "evals" / "baseline.json"


@dataclass(frozen=True)
class UpgradeDecision:
    approved: bool
    regressions: list[str] = field(default_factory=list)
    candidate_model: str = "unknown"
    baseline_model: str = "baseline"

    def to_dict(self) -> dict:
        return {
            "approved": self.approved,
            "regressions": self.regressions,
            "candidate_model": self.candidate_model,
            "baseline_model": self.baseline_model,
        }


def evaluate_upgrade(
    candidate_report: EvalReport, baseline: dict, candidate_model: str = "candidate"
) -> UpgradeDecision:
    """Approve the upgrade iff the candidate report has no regression vs baseline."""
    regressions = candidate_report.regressions(baseline)
    return UpgradeDecision(
        approved=not regressions,
        regressions=regressions,
        candidate_model=candidate_model,
    )


def load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text())


def run_gate(candidate_model: str = "deterministic-self-test") -> UpgradeDecision:
    """Self-test path: run the deterministic harness as the candidate and gate it
    against the committed baseline. (Model-dependent evals plug in the same way.)"""
    return evaluate_upgrade(run_evals(), load_baseline(), candidate_model)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoRedTeam model-upgrade gate")
    parser.add_argument("--candidate-model", default="deterministic-self-test")
    args = parser.parse_args(argv)

    decision = run_gate(args.candidate_model)
    print(json.dumps(decision.to_dict(), indent=2))
    if not decision.approved:
        print("\nUPGRADE BLOCKED: candidate regressed vs baseline.")
        return 1
    print("\nUPGRADE APPROVED: no regression vs baseline.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

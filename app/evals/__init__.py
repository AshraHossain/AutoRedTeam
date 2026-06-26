"""Evaluation harness — ground-truth precision/recall/F1 for AutoRedTeam's
deterministic decisions (detection, escalation, novelty).

See Notes.md (gitignored) Phase 1 for the rationale; the short version: a red-team
tool is only trustworthy if its own classifiers are measured, not assumed.
"""

from app.evals.metrics import BinaryMetrics, confusion_matrix, evaluate_binary

__all__ = ["BinaryMetrics", "confusion_matrix", "evaluate_binary"]

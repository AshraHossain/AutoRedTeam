"""Governance — operational audit trail, prompt versioning, and model-upgrade gate.

See Notes.md (gitignored) Phase 3 for rationale. Governance consumes Phase 1 evals
(the model-upgrade gate) and Phase 2 traces (the audit story), which is why it's
built last — it has something to stand on.
"""

# NOTE: deliberately does NOT import model_upgrade here. model_upgrade pulls in the
# eval->orchestrator->agents chain, and agents import governance.prompts — so eager
# import here creates a circular import. Import it explicitly:
#   from app.governance.model_upgrade import evaluate_upgrade
# audit and prompts are dependency-light and safe to re-export.
from app.governance.audit import record_event, verify_chain
from app.governance.prompts import all_prompts, get_prompt, verify_locks

__all__ = [
    "record_event",
    "verify_chain",
    "all_prompts",
    "get_prompt",
    "verify_locks",
]

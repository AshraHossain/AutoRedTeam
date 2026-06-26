"""Tracing — OTel-shaped span recording over the campaign graph.

See Notes.md (gitignored) Phase 2 for the rationale. Short version: once you trust
outputs (Phase 1 evals), you need to *see how they were produced* to debug and to
feed the governance audit trail (Phase 3).
"""

from app.tracing.tracer import Span, Tracer, get_tracer, traced_node

__all__ = ["Span", "Tracer", "get_tracer", "traced_node"]

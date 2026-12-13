"""A small async tracer.

Why not OpenTelemetry directly? OTel earns its keep when you have many services
and a collector/backend (Jaeger, Tempo) to ship spans to. AutoRedTeam is one
self-contained service, so a span recorder that writes to the DB we already run
is the lazy-correct choice — and because the row shape mirrors OTel
(trace_id / span_id / parent_span_id / attributes), exporting to a real OTel
backend later is an emit-function swap, not a rewrite.

Concurrency: parent/trace context is held in contextvars, so concurrent campaigns
(each its own asyncio task) get independent span trees without passing context
objects around by hand.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

_current_trace_id: ContextVar[str | None] = ContextVar("current_trace_id", default=None)
_current_span_id: ContextVar[str | None] = ContextVar("current_span_id", default=None)


@dataclass
class Span:
    span_id: str
    trace_id: str
    parent_span_id: str | None
    campaign_id: str | None
    name: str
    kind: str  # node | llm | tool | decision
    start_time: datetime
    status: str = "ok"
    end_time: datetime | None = None
    duration_ms: float | None = None
    attributes: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "parent_span_id": self.parent_span_id,
            "campaign_id": self.campaign_id,
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "duration_ms": self.duration_ms,
            "attributes": self.attributes,
        }


Emit = Callable[[Span], Awaitable[None]]


async def _noop_emit(span: Span) -> None:  # pragma: no cover - trivial
    return None


class Tracer:
    def __init__(self, emit: Emit | None = None) -> None:
        self.emit: Emit = emit or _noop_emit

    @asynccontextmanager
    async def span(
        self,
        name: str,
        kind: str = "node",
        campaign_id: str | None = None,
        attributes: dict | None = None,
    ):
        """Open a span around a block of work. Records duration, sets status to
        'error' and stamps the exception type on the span if the block raises
        (then re-raises — tracing must never swallow the real error)."""
        span_id = str(uuid.uuid4())
        # First span in a context becomes the trace root; nested spans inherit it.
        trace_id = _current_trace_id.get() or campaign_id or span_id
        parent_span_id = _current_span_id.get()
        span = Span(
            span_id=span_id,
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            campaign_id=campaign_id,
            name=name,
            kind=kind,
            start_time=datetime.now(timezone.utc),
            attributes=dict(attributes or {}),
        )
        trace_token = _current_trace_id.set(trace_id)
        span_token = _current_span_id.set(span_id)
        t0 = time.monotonic()
        try:
            yield span
        except Exception as exc:
            span.status = "error"
            span.attributes["error_type"] = type(exc).__name__
            span.attributes["error"] = str(exc)[:500]
            raise
        finally:
            span.end_time = datetime.now(timezone.utc)
            span.duration_ms = (time.monotonic() - t0) * 1000
            _current_span_id.reset(span_token)
            _current_trace_id.reset(trace_token)
            await self.emit(span)

    async def record_decision(
        self, name: str, campaign_id: str | None = None, attributes: dict | None = None
    ) -> None:
        """Emit an instantaneous span for a routing decision (zero duration).
        Parented to the current span so it shows up under the node that decided."""
        now = datetime.now(timezone.utc)
        span = Span(
            span_id=str(uuid.uuid4()),
            trace_id=_current_trace_id.get() or campaign_id or str(uuid.uuid4()),
            parent_span_id=_current_span_id.get(),
            campaign_id=campaign_id,
            name=name,
            kind="decision",
            start_time=now,
            end_time=now,
            duration_ms=0.0,
            attributes=dict(attributes or {}),
        )
        await self.emit(span)


async def _db_emit(span: Span) -> None:
    """Persist a span as a TraceSpan row. Imported lazily to avoid a circular
    import (db.models -> nothing tracing, but keep the tracer dependency-light)."""
    from app.db.database import SessionLocal
    from app.db.models import TraceSpan

    async with SessionLocal() as session:
        session.add(
            TraceSpan(
                span_id=span.span_id,
                trace_id=span.trace_id,
                parent_span_id=span.parent_span_id,
                campaign_id=span.campaign_id,
                name=span.name,
                kind=span.kind,
                status=span.status,
                start_time=span.start_time,
                end_time=span.end_time,
                duration_ms=span.duration_ms,
                attributes=span.attributes,
            )
        )
        await session.commit()


_TRACER: Tracer | None = None


def get_tracer() -> Tracer:
    """Process-wide DB-backed tracer used by the live orchestrator."""
    global _TRACER
    if _TRACER is None:
        _TRACER = Tracer(emit=_db_emit)
    return _TRACER


def traced_node(name: str):
    """Decorator that wraps a LangGraph node (async `fn(state) -> dict`) in a
    'node'-kind span, using the campaign_id from state as the trace id. Keeps the
    instrumentation out of the node bodies so the routing logic stays readable."""
    import functools

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(state):
            campaign_id = state.get("campaign_id") if isinstance(state, dict) else None
            async with get_tracer().span(name=name, kind="node", campaign_id=campaign_id):
                return await fn(state)

        return wrapper

    return decorator

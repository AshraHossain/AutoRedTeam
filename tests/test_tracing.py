"""Unit tests for the tracer — timing, parent/child nesting, trace-id
propagation, error status, and concurrency isolation. Uses a capturing emit so
no DB is needed."""

import asyncio

import pytest

from app.tracing.tracer import Span, Tracer


def _collector():
    spans: list[Span] = []

    async def emit(span: Span) -> None:
        spans.append(span)

    return spans, emit


async def test_span_emitted_on_exit():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("work", kind="node", campaign_id="c1"):
        pass
    assert len(spans) == 1
    assert spans[0].name == "work"
    assert spans[0].kind == "node"
    assert spans[0].campaign_id == "c1"


async def test_span_records_duration():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("slow", campaign_id="c1"):
        await asyncio.sleep(0.01)
    assert spans[0].duration_ms is not None
    # Invariant: a span that did work has positive measured duration. Avoid a tight
    # lower bound — Windows asyncio timer granularity makes exact ms flaky.
    assert spans[0].duration_ms > 0


async def test_span_sets_end_time():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("x", campaign_id="c1"):
        pass
    assert spans[0].end_time is not None
    assert spans[0].end_time >= spans[0].start_time


async def test_status_ok_on_success():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("ok", campaign_id="c1"):
        pass
    assert spans[0].status == "ok"


async def test_status_error_and_reraises_on_exception():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    with pytest.raises(ValueError, match="boom"):
        async with tracer.span("explode", campaign_id="c1"):
            raise ValueError("boom")
    assert len(spans) == 1  # span still emitted
    assert spans[0].status == "error"
    assert spans[0].attributes["error_type"] == "ValueError"
    assert "boom" in spans[0].attributes["error"]


async def test_trace_id_defaults_to_campaign_id():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("root", campaign_id="camp-42"):
        pass
    assert spans[0].trace_id == "camp-42"


async def test_nested_spans_share_trace_id():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("parent", campaign_id="c9"):
        async with tracer.span("child", campaign_id="c9"):
            pass
    child, parent = spans[0], spans[1]  # child exits first → emitted first
    assert child.name == "child"
    assert parent.name == "parent"
    assert child.trace_id == parent.trace_id == "c9"


async def test_child_parent_span_id_links_to_parent():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("parent", campaign_id="c9"):
        async with tracer.span("child", campaign_id="c9"):
            pass
    child, parent = spans[0], spans[1]
    assert child.parent_span_id == parent.span_id


async def test_root_span_has_no_parent():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("root", campaign_id="c1"):
        pass
    assert spans[0].parent_span_id is None


async def test_sibling_spans_have_same_parent():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("parent", campaign_id="c1"):
        async with tracer.span("a", campaign_id="c1"):
            pass
        async with tracer.span("b", campaign_id="c1"):
            pass
    a = next(s for s in spans if s.name == "a")
    b = next(s for s in spans if s.name == "b")
    parent = next(s for s in spans if s.name == "parent")
    assert a.parent_span_id == b.parent_span_id == parent.span_id


async def test_context_resets_after_span():
    """After a root span closes, a new root span must not inherit a stale parent."""
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("first", campaign_id="c1"):
        pass
    async with tracer.span("second", campaign_id="c1"):
        pass
    assert all(s.parent_span_id is None for s in spans)


async def test_record_decision_is_zero_duration():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    await tracer.record_decision("route", campaign_id="c1", attributes={"chosen": "x"})
    assert len(spans) == 1
    assert spans[0].kind == "decision"
    assert spans[0].duration_ms == 0.0
    assert spans[0].attributes["chosen"] == "x"


async def test_record_decision_parented_to_current_span():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("node", campaign_id="c1"):
        await tracer.record_decision("d", campaign_id="c1")
    decision = next(s for s in spans if s.kind == "decision")
    node = next(s for s in spans if s.name == "node")
    assert decision.parent_span_id == node.span_id


async def test_attributes_copied_not_shared():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    attrs = {"k": "v"}
    async with tracer.span("x", campaign_id="c1", attributes=attrs) as span:
        span.attributes["extra"] = 1
    assert "extra" not in attrs  # mutating the span must not mutate caller's dict


async def test_concurrent_traces_are_isolated():
    """Two concurrent tasks must not see each other's parent context."""
    spans, emit = _collector()
    tracer = Tracer(emit=emit)

    async def trace(cid: str):
        async with tracer.span(f"root-{cid}", campaign_id=cid):
            await asyncio.sleep(0.005)
            async with tracer.span(f"child-{cid}", campaign_id=cid):
                await asyncio.sleep(0.005)

    await asyncio.gather(trace("A"), trace("B"))
    for cid in ("A", "B"):
        root = next(s for s in spans if s.name == f"root-{cid}")
        child = next(s for s in spans if s.name == f"child-{cid}")
        assert child.parent_span_id == root.span_id
        assert root.trace_id == child.trace_id == cid


async def test_span_to_dict_keys():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("x", campaign_id="c1"):
        pass
    d = spans[0].to_dict()
    assert set(d) >= {
        "span_id",
        "trace_id",
        "parent_span_id",
        "name",
        "kind",
        "status",
        "start_time",
        "end_time",
        "duration_ms",
        "attributes",
    }


async def test_default_tracer_noop_emit_does_not_crash():
    tracer = Tracer()  # no emit
    async with tracer.span("x", campaign_id="c1"):
        pass  # must not raise

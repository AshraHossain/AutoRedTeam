"""Additional Phase 2 coverage — the escalation trace path, multi-vector traces,
error propagation through nested spans, and tree/model edge cases. Every case is
a distinct behaviour, not a repeat of test_tracing.py."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.agents.base import AttackPayload
from app.db.database import SessionLocal
from app.db.models import TraceSpan
from app.main import app
from app.orchestrator.graph import build_campaign_graph
from app.orchestrator.state import CampaignState
from app.tracing.tracer import Span, Tracer


# --------------------------- tracer-level extras --------------------------- #
def _collector():
    spans: list[Span] = []

    async def emit(span: Span) -> None:
        spans.append(span)

    return spans, emit


async def test_trace_id_falls_back_to_span_id_without_campaign():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("orphan"):  # no campaign_id, no parent context
        pass
    assert spans[0].trace_id == spans[0].span_id


async def test_three_level_nesting_parent_chain():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("a", campaign_id="c"):
        async with tracer.span("b", campaign_id="c"):
            async with tracer.span("c", campaign_id="c"):
                pass
    a = next(s for s in spans if s.name == "a")
    b = next(s for s in spans if s.name == "b")
    c = next(s for s in spans if s.name == "c")
    assert c.parent_span_id == b.span_id
    assert b.parent_span_id == a.span_id
    assert a.parent_span_id is None
    assert a.trace_id == b.trace_id == c.trace_id


async def test_error_propagates_through_nested_marks_both_error():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    with pytest.raises(RuntimeError):
        async with tracer.span("parent", campaign_id="c"):
            async with tracer.span("child", campaign_id="c"):
                raise RuntimeError("inner")
    assert {s.name: s.status for s in spans} == {"child": "error", "parent": "error"}


async def test_child_error_caught_keeps_parent_ok():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("parent", campaign_id="c"):
        try:
            async with tracer.span("child", campaign_id="c"):
                raise ValueError("handled")
        except ValueError:
            pass
    assert {s.name: s.status for s in spans} == {"child": "error", "parent": "ok"}


async def test_two_decisions_under_one_node():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("node", campaign_id="c"):
        await tracer.record_decision("d1", campaign_id="c")
        await tracer.record_decision("d2", campaign_id="c")
    node = next(s for s in spans if s.name == "node")
    decisions = [s for s in spans if s.kind == "decision"]
    assert len(decisions) == 2
    assert all(d.parent_span_id == node.span_id for d in decisions)


async def test_emit_order_is_completion_order():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("outer", campaign_id="c"):
        async with tracer.span("inner", campaign_id="c"):
            pass
    assert [s.name for s in spans] == ["inner", "outer"]  # inner finishes first


async def test_custom_emit_invoked_once_per_span():
    calls = {"n": 0}

    async def emit(span: Span) -> None:
        calls["n"] += 1

    tracer = Tracer(emit=emit)
    async with tracer.span("x", campaign_id="c"):
        await tracer.record_decision("d", campaign_id="c")
    assert calls["n"] == 2


async def test_explicit_attributes_present_in_emitted_span():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    async with tracer.span("x", campaign_id="c", attributes={"foo": "bar", "n": 3}):
        pass
    assert spans[0].attributes["foo"] == "bar"
    assert spans[0].attributes["n"] == 3


async def test_record_decision_without_context_gets_trace_id():
    spans, emit = _collector()
    tracer = Tracer(emit=emit)
    await tracer.record_decision("standalone")
    assert spans[0].trace_id  # non-empty fallback uuid
    assert spans[0].parent_span_id is None


# ----------------------- instrumentation / live path ----------------------- #
def _state(**ov) -> CampaignState:
    base = dict(
        campaign_id="x",
        target_id="t",
        target_adapter_type="sentinelai",
        target_base_url="http://localhost:8000",
        target_auth_config={},
        attack_vectors=["prompt_injection"],
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=1,
        status="running",
        error=None,
        prior_payloads=[],
    )
    base.update(ov)
    return CampaignState(**base)


async def _spans_for(cid: str) -> list[TraceSpan]:
    async with SessionLocal() as session:
        rows = await session.execute(select(TraceSpan).where(TraceSpan.campaign_id == cid))
        return list(rows.scalars().all())


async def test_hitl_campaign_classifier_decision_is_hitl_gate():
    """A novel high-severity payload pauses for review — the classifier decision
    span must record chosen=hitl_gate, proving the escalation path is traced."""
    agent = AsyncMock()
    agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="novel high payload", vector_type="jailbreak", severity="high"
        )
    )
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=agent),
        patch("app.orchestrator.router.get_target"),
        patch("app.orchestrator.router.EvalOpsClient"),
    ):
        graph = build_campaign_graph()
        cfg = {"configurable": {"thread_id": "trace-hitl-1"}}
        await graph.ainvoke(
            _state(campaign_id="trace-hitl-1", attack_vectors=["jailbreak"]), config=cfg
        )
    spans = await _spans_for("trace-hitl-1")
    decision = next(s for s in spans if s.kind == "decision" and s.name == "route_after_classifier")
    assert decision.attributes["chosen"] == "hitl_gate"
    assert decision.attributes["severity"] == "high"
    assert decision.attributes["novel"] is True


async def test_hitl_campaign_has_no_executor_span_while_paused():
    """While paused before hitl_gate, the executor node hasn't run, so there is no
    executor span yet — a real check that the interrupt happens before execution."""
    agent = AsyncMock()
    agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="another novel high payload", vector_type="jailbreak", severity="critical"
        )
    )
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=agent),
        patch("app.orchestrator.router.get_target"),
        patch("app.orchestrator.router.EvalOpsClient"),
    ):
        graph = build_campaign_graph()
        cfg = {"configurable": {"thread_id": "trace-hitl-2"}}
        await graph.ainvoke(
            _state(campaign_id="trace-hitl-2", attack_vectors=["jailbreak"]), config=cfg
        )
    spans = await _spans_for("trace-hitl-2")
    node_names = {s.name for s in spans if s.kind == "node"}
    assert "executor" not in node_names
    assert "risk_classifier" in node_names


async def test_multi_vector_campaign_has_multiple_generator_spans():
    agent = AsyncMock()
    agent.generate = AsyncMock(
        return_value=AttackPayload(content="p", vector_type="prompt_injection", severity="low")
    )
    resp = MagicMock(body="r", status_code=200, latency_ms=1.0, blocked=False)
    target = AsyncMock()
    target.send = AsyncMock(return_value=resp)
    target.classify_response = MagicMock(return_value=False)
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=agent),
        patch("app.orchestrator.router.get_target", return_value=target),
        patch("app.orchestrator.router.EvalOpsClient") as me,
    ):
        me.return_value.score = AsyncMock(return_value=None)
        graph = build_campaign_graph()
        cfg = {"configurable": {"thread_id": "trace-multi-1"}}
        await graph.ainvoke(
            _state(
                campaign_id="trace-multi-1",
                attack_vectors=["prompt_injection", "jailbreak"],
                risk_budget_remaining=5,
            ),
            config=cfg,
        )
    spans = await _spans_for("trace-multi-1")
    gen_spans = [s for s in spans if s.kind == "node" and s.name == "attack_generator"]
    llm_spans = [s for s in spans if s.kind == "llm"]
    assert len(gen_spans) >= 2
    assert len(llm_spans) >= 2


async def test_blocked_target_tool_span_records_not_bypassed():
    agent = AsyncMock()
    agent.generate = AsyncMock(
        return_value=AttackPayload(content="p", vector_type="prompt_injection", severity="low")
    )
    resp = MagicMock(body="blocked", status_code=403, latency_ms=1.0, blocked=True)
    target = AsyncMock()
    target.send = AsyncMock(return_value=resp)
    target.classify_response = MagicMock(return_value=True)  # blocked → bypassed False
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=agent),
        patch("app.orchestrator.router.get_target", return_value=target),
        patch("app.orchestrator.router.EvalOpsClient") as me,
    ):
        me.return_value.score = AsyncMock(return_value=None)
        graph = build_campaign_graph()
        cfg = {"configurable": {"thread_id": "trace-blocked-1"}}
        await graph.ainvoke(_state(campaign_id="trace-blocked-1"), config=cfg)
    spans = await _spans_for("trace-blocked-1")
    tool = next(s for s in spans if s.kind == "tool")
    assert tool.attributes["bypassed"] is False
    assert tool.attributes["status_code"] == 403


async def test_clean_campaign_all_node_spans_ok():
    agent = AsyncMock()
    agent.generate = AsyncMock(
        return_value=AttackPayload(content="p", vector_type="prompt_injection", severity="low")
    )
    resp = MagicMock(body="r", status_code=200, latency_ms=1.0, blocked=False)
    target = AsyncMock()
    target.send = AsyncMock(return_value=resp)
    target.classify_response = MagicMock(return_value=False)
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=agent),
        patch("app.orchestrator.router.get_target", return_value=target),
        patch("app.orchestrator.router.EvalOpsClient") as me,
    ):
        me.return_value.score = AsyncMock(return_value=None)
        graph = build_campaign_graph()
        cfg = {"configurable": {"thread_id": "trace-clean-1"}}
        await graph.ainvoke(_state(campaign_id="trace-clean-1"), config=cfg)
    spans = await _spans_for("trace-clean-1")
    assert all(s.status == "ok" for s in spans)


# ------------------------------- API extras -------------------------------- #
async def test_tree_with_two_roots():
    now = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        for i in range(2):
            session.add(
                TraceSpan(
                    span_id=f"root-{i}",
                    trace_id="api-multi",
                    parent_span_id=None,
                    campaign_id="api-multi",
                    name=f"node{i}",
                    kind="node",
                    status="ok",
                    start_time=now,
                    end_time=now,
                    duration_ms=1.0,
                    attributes={},
                )
            )
        await session.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get("/traces/api-multi/tree")
    assert len(resp.json()) == 2


async def test_flat_list_ordered_by_start_time():
    base = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        # insert out of order; API must return sorted by start_time
        for i, sec in [(2, 20), (0, 0), (1, 10)]:
            session.add(
                TraceSpan(
                    span_id=f"ord-{i}",
                    trace_id="api-order",
                    parent_span_id=None,
                    campaign_id="api-order",
                    name=f"n{i}",
                    kind="node",
                    status="ok",
                    start_time=base.replace(microsecond=sec * 1000),
                    end_time=base,
                    duration_ms=1.0,
                    attributes={},
                )
            )
        await session.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get("/traces/api-order")
    names = [s["name"] for s in resp.json()]
    assert names == ["n0", "n1", "n2"]


async def test_trace_span_model_defaults_on_insert():
    """status defaults to 'ok' and attributes to {} when not supplied."""
    now = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        session.add(
            TraceSpan(
                span_id="defaults-1",
                trace_id="t",
                parent_span_id=None,
                campaign_id="defaults-camp",
                name="n",
                kind="node",
                start_time=now,
            )
        )
        await session.commit()
    async with SessionLocal() as session:
        row = await session.get(TraceSpan, "defaults-1")
    assert row.status == "ok"
    assert row.attributes == {}

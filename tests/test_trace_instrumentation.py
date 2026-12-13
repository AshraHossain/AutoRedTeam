"""Integration tests: running a real campaign graph must persist a trace of
spans (nodes + LLM call + tool call + routing decisions) to the DB. These prove
the instrumentation is wired into the live code path, not just the tracer in
isolation."""

from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import select

from app.agents.base import AttackPayload
from app.db.database import SessionLocal
from app.db.models import TraceSpan
from app.orchestrator.graph import build_campaign_graph
from app.orchestrator.state import CampaignState
from app.tracing.tracer import Tracer, _db_emit


def _make_state(**overrides) -> CampaignState:
    defaults: dict = {
        "campaign_id": "trace-camp-1",
        "target_id": "t-1",
        "target_adapter_type": "sentinelai",
        "target_base_url": "http://localhost:8000",
        "target_auth_config": {},
        "attack_vectors": ["prompt_injection"],
        "current_vector_index": 0,
        "results": [],
        "pending_approval_id": None,
        "risk_budget_remaining": 1,
        "status": "running",
        "error": None,
        "prior_payloads": [],
    }
    defaults.update(overrides)
    return CampaignState(**defaults)


async def _run_campaign(campaign_id: str) -> None:
    mock_target_resp = MagicMock(body="resp", status_code=200, latency_ms=5.0, blocked=False)
    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)
    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="payload", vector_type="prompt_injection", severity="low"
        )
    )

    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value=None)
        graph = build_campaign_graph()
        await graph.ainvoke(
            _make_state(campaign_id=campaign_id),
            config={"configurable": {"thread_id": campaign_id}},
        )


async def _spans_for(campaign_id: str) -> list[TraceSpan]:
    async with SessionLocal() as session:
        rows = await session.execute(select(TraceSpan).where(TraceSpan.campaign_id == campaign_id))
        return list(rows.scalars().all())


async def test_db_emit_persists_a_span():
    tracer = Tracer(emit=_db_emit)
    async with tracer.span("manual", kind="node", campaign_id="emit-test-1"):
        pass
    spans = await _spans_for("emit-test-1")
    assert len(spans) == 1
    assert spans[0].name == "manual"
    assert spans[0].status == "ok"


async def test_campaign_produces_spans():
    await _run_campaign("trace-camp-A")
    spans = await _spans_for("trace-camp-A")
    assert len(spans) > 0


async def test_campaign_trace_id_equals_campaign_id():
    await _run_campaign("trace-camp-B")
    spans = await _spans_for("trace-camp-B")
    assert all(s.trace_id == "trace-camp-B" for s in spans)


async def test_campaign_has_node_spans_for_each_node():
    await _run_campaign("trace-camp-C")
    spans = await _spans_for("trace-camp-C")
    node_names = {s.name for s in spans if s.kind == "node"}
    # low severity → no HITL gate; expect the main-line nodes to all be traced.
    for expected in {
        "planner",
        "attack_generator",
        "risk_classifier",
        "executor",
        "scorer",
        "router",
        "reporter",
    }:
        assert expected in node_names, f"missing node span: {expected}"


async def test_campaign_has_llm_span():
    await _run_campaign("trace-camp-D")
    spans = await _spans_for("trace-camp-D")
    llm_spans = [s for s in spans if s.kind == "llm"]
    assert llm_spans, "expected an llm span for attack generation"
    assert llm_spans[0].attributes.get("vector") == "prompt_injection"


async def test_campaign_has_tool_span():
    await _run_campaign("trace-camp-E")
    spans = await _spans_for("trace-camp-E")
    tool_spans = [s for s in spans if s.kind == "tool"]
    assert tool_spans, "expected a tool span for the target call"
    assert tool_spans[0].attributes.get("status_code") == 200
    assert tool_spans[0].attributes.get("bypassed") is True


async def test_campaign_has_decision_spans():
    await _run_campaign("trace-camp-F")
    spans = await _spans_for("trace-camp-F")
    decisions = {s.name for s in spans if s.kind == "decision"}
    assert "route_after_classifier" in decisions
    assert "route_after_router" in decisions


async def test_classifier_decision_records_chosen_path():
    await _run_campaign("trace-camp-G")
    spans = await _spans_for("trace-camp-G")
    decision = next(s for s in spans if s.kind == "decision" and s.name == "route_after_classifier")
    # low severity → routed straight to executor, not hitl_gate
    assert decision.attributes["chosen"] == "executor"


async def test_all_spans_have_nonnegative_duration():
    await _run_campaign("trace-camp-H")
    spans = await _spans_for("trace-camp-H")
    for s in spans:
        assert s.duration_ms is not None
        assert s.duration_ms >= 0


async def test_llm_and_tool_spans_parented_under_a_node():
    await _run_campaign("trace-camp-I")
    spans = await _spans_for("trace-camp-I")
    by_id = {s.span_id: s for s in spans}
    for s in spans:
        if s.kind in ("llm", "tool"):
            assert s.parent_span_id in by_id, f"{s.kind} span should nest under a node"
            assert by_id[s.parent_span_id].kind == "node"

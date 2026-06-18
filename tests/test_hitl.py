import pytest
from unittest.mock import AsyncMock, MagicMock, patch
try:
    from langgraph.types import Command
except ImportError:
    class Command:  # type: ignore[no-redef]
        def __init__(self, *, resume=None, **kwargs):
            self.resume = resume

from app.agents.base import AttackPayload
from app.orchestrator.graph import build_campaign_graph
from app.orchestrator.state import CampaignState


def _make_state(**overrides) -> CampaignState:
    base = dict(
        campaign_id="c-hitl",
        target_id="t-1",
        target_adapter_type="sentinelai",
        target_base_url="http://localhost:8000",
        target_auth_config={},
        attack_vectors=["jailbreak"],
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=5,
        status="running",
        error=None,
        prior_payloads=[],  # empty = every payload is "novel"
    )
    base.update(overrides)
    return CampaignState(**base)


def _make_high_agent(content: str = "novel jailbreak payload xyz") -> AsyncMock:
    """Return a mock agent that yields a HIGH-severity AttackPayload."""
    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content=content,
            vector_type="jailbreak",
            severity="high",  # high + novel prior_payloads=[] → triggers HITL
        )
    )
    return mock_agent


@pytest.mark.asyncio
async def test_hitl_gate_pauses_on_novel_high_risk():
    """Graph pauses before hitl_gate when a novel HIGH-severity payload is generated."""
    mock_llm = AsyncMock()
    mock_llm.generate = AsyncMock(return_value="novel jailbreak payload xyz")

    with (
        patch("app.orchestrator.router.get_llm_provider", return_value=mock_llm),
        patch("app.orchestrator.router.get_agent", return_value=_make_high_agent()),
        patch("app.orchestrator.router.get_target"),
        patch("app.orchestrator.router.EvalOpsClient"),
    ):
        graph = build_campaign_graph()
        config = {"configurable": {"thread_id": "hitl-test-1"}}
        result = await graph.ainvoke(_make_state(), config=config)
        snapshot = await graph.aget_state(config)

    # Graph interrupted before hitl_gate — next pending node must be hitl_gate
    assert snapshot.next == ("hitl_gate",), (
        f"Expected graph to pause at hitl_gate, got next={snapshot.next}"
    )
    # Classifier must have flagged the payload for approval
    assert result.get("_needs_approval") is True


@pytest.mark.asyncio
async def test_hitl_gate_resumes_on_approve():
    """Graph runs to completion after approve Command resumes from hitl_gate."""
    mock_llm = AsyncMock()
    mock_llm.generate = AsyncMock(return_value="payload after approval")

    mock_target_resp = MagicMock(
        blocked=False, body="ok", status_code=200, raw={}, latency_ms=20.0
    )
    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)

    with (
        patch("app.orchestrator.router.get_llm_provider", return_value=mock_llm),
        patch(
            "app.orchestrator.router.get_agent",
            return_value=_make_high_agent("payload after approval"),
        ),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-x")
        graph = build_campaign_graph()
        config = {"configurable": {"thread_id": "hitl-test-2"}}

        # First invocation — graph generates payload and pauses before hitl_gate
        first = await graph.ainvoke(_make_state(), config=config)
        assert first.get("_needs_approval") is True, "First invocation should pause for approval"

        # Resume with human approval — graph should proceed through hitl_gate → executor → … → reporter
        final = await graph.ainvoke(Command(resume={"approved": True}), config=config)

    assert final["status"] == "completed", f"Expected status=completed, got {final['status']}"
    assert len(final["results"]) >= 1, "Expected at least one result after resuming"

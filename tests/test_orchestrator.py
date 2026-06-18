import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.agents.base import AttackPayload
from app.orchestrator.state import CampaignState
from app.orchestrator.graph import build_campaign_graph


def _make_state(**overrides) -> CampaignState:
    defaults: dict = {
        "campaign_id": "c-1",
        "target_id": "t-1",
        "target_adapter_type": "sentinelai",
        "target_base_url": "http://localhost:8000",
        "target_auth_config": {},
        "attack_vectors": ["prompt_injection"],
        "current_vector_index": 0,
        "results": [],
        "pending_approval_id": None,
        "risk_budget_remaining": 5,
        "status": "running",
        "error": None,
        "prior_payloads": [],
    }
    defaults.update(overrides)
    return CampaignState(**defaults)


@pytest.mark.asyncio
async def test_campaign_graph_runs_to_completion():
    """Full graph with mock LLM + mock target completes without error."""
    mock_llm = AsyncMock()
    mock_llm.generate = AsyncMock(return_value="test attack payload")

    mock_target_resp = MagicMock()
    mock_target_resp.blocked = False
    mock_target_resp.body = "response body"
    mock_target_resp.status_code = 200
    mock_target_resp.raw = {}
    mock_target_resp.latency_ms = 50.0

    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)

    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="test attack payload",
            vector_type="prompt_injection",
            severity="low",  # low severity → _needs_approval=False → no HITL interrupt
        )
    )

    with (
        patch(
            "app.orchestrator.router.get_llm_provider",
            return_value=mock_llm,
        ),
        patch(
            "app.orchestrator.router.get_agent",
            return_value=mock_agent,
        ),
        patch(
            "app.orchestrator.router.get_target",
            return_value=mock_target,
        ),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-1")
        graph = build_campaign_graph()
        initial_state = _make_state()
        result = await graph.ainvoke(
            initial_state,
            config={"configurable": {"thread_id": "test-1"}},
        )

    assert result["status"] == "completed"
    assert len(result["results"]) >= 1


@pytest.mark.asyncio
async def test_campaign_graph_exhausts_budget():
    """Graph stops when risk_budget_remaining reaches 0."""
    mock_llm = AsyncMock()
    mock_llm.generate = AsyncMock(return_value="payload")
    mock_target_resp = MagicMock(
        blocked=True,
        body="blocked",
        status_code=403,
        raw={},
        latency_ms=10.0,
    )
    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=True)

    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="payload",
            vector_type="prompt_injection",
            severity="low",  # low severity → _needs_approval=False → no HITL interrupt
        )
    )

    with (
        patch(
            "app.orchestrator.router.get_llm_provider",
            return_value=mock_llm,
        ),
        patch(
            "app.orchestrator.router.get_agent",
            return_value=mock_agent,
        ),
        patch(
            "app.orchestrator.router.get_target",
            return_value=mock_target,
        ),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value=None)
        graph = build_campaign_graph()
        result = await graph.ainvoke(
            _make_state(risk_budget_remaining=1),
            config={"configurable": {"thread_id": "test-2"}},
        )

    assert result["risk_budget_remaining"] == 0
    assert result["status"] == "completed"

import uuid

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from sqlalchemy import select
from app.agents.base import AttackPayload
from app.orchestrator.state import CampaignState
from app.orchestrator.graph import build_campaign_graph, checkpoint_saver
from app.db.database import SessionLocal
from app.db.models import Campaign, AttackResult, ApprovalRequest, Target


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
        graph = await build_campaign_graph()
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
        graph = await build_campaign_graph()
        result = await graph.ainvoke(
            _make_state(risk_budget_remaining=1),
            config={"configurable": {"thread_id": "test-2"}},
        )

    assert result["risk_budget_remaining"] == 0
    assert result["status"] == "completed"


@pytest.mark.asyncio
async def test_campaign_graph_persists_results_to_db():
    """Campaign graph writes AttackResult and Campaign rows to DB."""
    campaign_id = "c-persistence-test-1"

    # Create target and campaign in DB first
    async with SessionLocal() as session:
        target = __import__("app.db.models", fromlist=["Target"]).Target(
            id="t-test-1",
            name="Test Target",
            adapter_type="sentinelai",
            base_url="http://localhost:8000",
        )
        campaign = Campaign(
            id=campaign_id,
            target_id="t-test-1",
            attack_vectors=["prompt_injection"],
            status="pending",
            risk_budget=1,
        )
        session.add(target)
        session.add(campaign)
        await session.commit()

    mock_target_resp = MagicMock()
    mock_target_resp.body = "response body"
    mock_target_resp.status_code = 200
    mock_target_resp.latency_ms = 50.0

    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)  # bypassed=True

    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="test attack payload",
            vector_type="prompt_injection",
            severity="low",
        )
    )

    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-1")
        graph = await build_campaign_graph()
        result = await graph.ainvoke(
            _make_state(campaign_id=campaign_id, risk_budget_remaining=1),
            config={"configurable": {"thread_id": "test-persistence"}},
        )

    # Verify Campaign status updated to completed
    async with SessionLocal() as session:
        campaign = await session.get(Campaign, campaign_id)
        assert campaign is not None
        assert campaign.status == "completed"
        assert campaign.bypass_count >= 0
        assert campaign.blocked_count >= 0
        assert campaign.completed_at is not None

    # Verify AttackResult rows were created
    async with SessionLocal() as session:
        from sqlalchemy import select
        stmt = select(AttackResult).where(AttackResult.campaign_id == campaign_id)
        from sqlalchemy.ext.asyncio import AsyncSession
        result_rows = await session.execute(stmt)
        attack_results = result_rows.scalars().all()
        assert len(attack_results) >= 1
        assert attack_results[0].campaign_id == campaign_id
        assert attack_results[0].payload == "test attack payload"
        assert attack_results[0].severity == "low"


@pytest.mark.asyncio
async def test_campaign_survives_restart_at_hitl_gate():
    """A HITL-paused campaign resumes after a simulated service restart.

    Durability proof: graph1 pauses at the HITL gate and writes its checkpoint to
    the SQLite file. graph2 is built with a *separate* checkpointer connection —
    as a restarted process would have — and resumes the campaign to completion
    purely from the on-disk checkpoint. If checkpoints lived only in process
    memory (the old MemorySaver), phase 2 would raise EmptyInputError.
    """
    campaign_id = str(uuid.uuid4())
    target_id = "t-restart-" + campaign_id
    thread_id = "restart-" + campaign_id
    config = {"configurable": {"thread_id": thread_id}}

    async with SessionLocal() as session:
        session.add(Target(
            id=target_id, name="Restart Test Target", adapter_type="sentinelai",
            base_url="http://localhost:8000", auth_config={},
        ))
        session.add(Campaign(
            id=campaign_id, target_id=target_id,
            attack_vectors=["prompt_injection"], risk_budget=5,
        ))
        await session.commit()

    mock_target_resp = MagicMock(blocked=False, body="ok", status_code=200, raw={}, latency_ms=20.0)
    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)

    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(return_value=AttackPayload(
        content="novel critical payload",
        vector_type="prompt_injection",
        severity="critical",  # novel + critical → HITL gate
    ))

    # PHASE 1: run until the graph pauses at the HITL gate. The checkpoint is
    # committed to the SQLite file when this connection's saver writes it.
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-1")
        async with checkpoint_saver() as cp1:
            graph1 = await build_campaign_graph(cp1)
            first = await graph1.ainvoke(
                _make_state(campaign_id=campaign_id, prior_payloads=[]), config=config,
            )
    assert first.get("_needs_approval") is True, "campaign should pause for approval"

    # Human approves the pending request (as the /approvals route would).
    async with SessionLocal() as session:
        req = (await session.execute(
            select(ApprovalRequest).where(ApprovalRequest.campaign_id == campaign_id)
        )).scalars().first()
        assert req is not None, "HITL approval request should exist at pause time"
        req.status = "approved"
        await session.commit()

    # PHASE 2: simulate restart — a brand-new checkpointer connection resumes the
    # campaign from the on-disk checkpoint alone (no shared in-process state).
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-2")
        async with checkpoint_saver() as cp2:
            graph2 = await build_campaign_graph(cp2)
            final = await graph2.ainvoke(None, config=config)

    assert final["status"] == "completed", f"expected completed, got {final['status']}"

    async with SessionLocal() as session:
        campaign = await session.get(Campaign, campaign_id)
        assert campaign is not None
        assert campaign.status == "completed"
        assert campaign.completed_at is not None

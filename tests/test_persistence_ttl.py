"""TDD tests for M6: durable SQLite LangGraph checkpointing across restarts
and ApprovalRequest TTL auto-expiry."""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.base import AttackPayload
from app.db.database import SessionLocal
from app.db.models import ApprovalRequest, Campaign, Target, utcnow_naive
from app.governance.audit import verify_chain
from app.main import app
from app.orchestrator.checkpointer import SqliteCheckpointSaver, sqlite_path_from_url
from app.orchestrator.graph import build_campaign_graph
from app.orchestrator.state import CampaignState


def _make_state(campaign_id: str) -> CampaignState:
    return CampaignState(
        campaign_id=campaign_id,
        target_id="t-durable",
        target_adapter_type="sentinelai",
        target_base_url="http://localhost:8000",
        target_auth_config={},
        attack_vectors=["jailbreak"],
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=1,
        status="running",
        error=None,
        prior_payloads=[],
    )


@pytest.mark.unit
def test_sqlite_path_from_url_variants():
    assert sqlite_path_from_url("sqlite+aiosqlite:///./autoredteam.db") == "./autoredteam.db"
    assert sqlite_path_from_url("sqlite+aiosqlite:////app/data/app.db") == "/app/data/app.db"
    assert sqlite_path_from_url("sqlite+aiosqlite:///:memory:") == ":memory:"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_durable_checkpointer_resumes_hitl_after_restart(tmp_path):
    """A paused HITL campaign must resume cleanly on a brand-new checkpointer instance."""
    db_file = str(tmp_path / "checkpoints.db")
    config = {"configurable": {"thread_id": "durable-restart-1"}}

    mock_agent = AsyncMock()
    mock_agent.generate = AsyncMock(
        return_value=AttackPayload(
            content="novel durable payload",
            vector_type="jailbreak",
            severity="high",
        )
    )
    mock_target_resp = MagicMock(blocked=False, body="ok", status_code=200, raw={}, latency_ms=10.0)
    mock_target = AsyncMock()
    mock_target.send = AsyncMock(return_value=mock_target_resp)
    mock_target.classify_response = MagicMock(return_value=False)

    # Process 1: launch campaign and pause at hitl_gate
    saver_before = SqliteCheckpointSaver(db_file)
    graph_before = build_campaign_graph(checkpointer=saver_before)
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-1")
        paused = await graph_before.ainvoke(_make_state("c-durable-1"), config=config)
        assert paused.get("_needs_approval") is True
    saver_before.close()

    # Simulated restart: brand-new saver + freshly compiled graph reading from same SQLite file
    saver_after = SqliteCheckpointSaver(db_file)
    graph_after = build_campaign_graph(checkpointer=saver_after)
    with (
        patch("app.orchestrator.router.get_llm_provider"),
        patch("app.orchestrator.router.get_agent", return_value=mock_agent),
        patch("app.orchestrator.router.get_target", return_value=mock_target),
        patch("app.orchestrator.router.EvalOpsClient") as mock_eval,
    ):
        mock_eval.return_value.score = AsyncMock(return_value="job-2")
        snapshot = await graph_after.aget_state(config)
        assert snapshot.next == ("hitl_gate",)
        final = await graph_after.ainvoke(None, config=config)
    saver_after.close()

    assert final["status"] == "completed"
    assert len(final["results"]) == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_stale_approvals_expire_on_list_and_block_approve():
    """Pending approvals older than approval_timeout_minutes auto-expire, cancel their
    campaign, log a hash-chained AuditEvent, and reject late approve attempts with 409."""
    old_time = utcnow_naive() - timedelta(minutes=120)
    fresh_time = utcnow_naive() - timedelta(minutes=5)

    async with SessionLocal() as session:
        session.add(
            Target(
                id="t-ttl",
                name="TTLTarget",
                adapter_type="sentinelai",
                base_url="http://localhost:8000",
                auth_config={},
            )
        )
        session.add_all(
            [
                Campaign(
                    id="c-ttl-old",
                    target_id="t-ttl",
                    attack_vectors=["jailbreak"],
                    status="paused",
                    risk_budget=1,
                ),
                Campaign(
                    id="c-ttl-fresh",
                    target_id="t-ttl",
                    attack_vectors=["jailbreak"],
                    status="paused",
                    risk_budget=1,
                ),
            ]
        )
        session.add_all(
            [
                ApprovalRequest(
                    id="appr-expired",
                    campaign_id="c-ttl-old",
                    payload="old payload",
                    risk_reason="Novel high payload",
                    severity="high",
                    status="pending",
                    created_at=old_time,
                ),
                ApprovalRequest(
                    id="appr-fresh",
                    campaign_id="c-ttl-fresh",
                    payload="fresh payload",
                    risk_reason="Novel high payload",
                    severity="high",
                    status="pending",
                    created_at=fresh_time,
                ),
            ]
        )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        pending_resp = await client.get("/approvals/pending")
        assert pending_resp.status_code == 200
        ids = [row["id"] for row in pending_resp.json()]
        assert "appr-fresh" in ids
        assert "appr-expired" not in ids

        late_approve = await client.post("/approvals/appr-expired/approve")
        assert late_approve.status_code == 409

    async with SessionLocal() as session:
        expired_req = await session.get(ApprovalRequest, "appr-expired")
        old_camp = await session.get(Campaign, "c-ttl-old")
        assert expired_req is not None and expired_req.status == "expired"
        assert expired_req.decided_by == "system"
        assert expired_req.decided_at is not None
        assert old_camp is not None and old_camp.status == "cancelled"

    assert await verify_chain() == []

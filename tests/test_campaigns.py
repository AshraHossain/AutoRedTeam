# tests/test_campaigns.py
import pytest
import asyncio
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.db.database import SessionLocal
from app.db.models import Campaign, AttackResult, Target


@pytest.mark.asyncio
async def test_run_campaign_target_not_found():
    """POST /campaigns/run with unknown target_id returns 404."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/campaigns/run",
            json={
                "target_id": "nonexistent-target",
                "attack_vectors": ["prompt_injection"],
                "risk_budget": 5,
            },
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_campaign_not_found():
    """GET /campaigns/{id} with unknown id returns 404."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/campaigns/nonexistent-id")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_campaigns_returns_list():
    """GET /campaigns returns a list (possibly empty)."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/campaigns")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.asyncio
async def test_campaign_persistence_flow():
    """
    E2E test: Register target, run campaign, verify persistence.
    After orchestrator completes, campaign status and results should be in DB.
    """
    # 1. Register a target
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        target_resp = await client.post(
            "/targets/register",
            json={
                "name": "E2E Test Target",
                "adapter_type": "sentinelai",
                "base_url": "http://localhost:8000",
                "auth_config": {},
            },
        )
    assert target_resp.status_code == 201
    target_id = target_resp.json()["id"]

    # 2. Run a campaign (returns 202 Accepted, orchestrator runs in background)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        campaign_resp = await client.post(
            "/campaigns/run",
            json={
                "target_id": target_id,
                "attack_vectors": ["prompt_injection"],
                "risk_budget": 1,
            },
        )
    assert campaign_resp.status_code == 202
    campaign_id = campaign_resp.json()["campaign_id"]

    # 3. Wait a moment for orchestrator to process
    # (In production, would poll /campaigns/{id} until status != "pending")
    await asyncio.sleep(1)

    # 4. Verify campaign record exists and has initial status
    async with SessionLocal() as session:
        campaign = await session.get(Campaign, campaign_id)
        assert campaign is not None
        assert campaign.id == campaign_id
        assert campaign.target_id == target_id
        # After orchestrator completes, status should be "completed"
        # (Note: in this test, orchestrator may still be running or already completed)

    # 5. Verify API endpoint returns campaign data
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        get_resp = await client.get(f"/campaigns/{campaign_id}")
    assert get_resp.status_code == 200
    campaign_data = get_resp.json()
    assert campaign_data["id"] == campaign_id
    assert campaign_data["target_id"] == target_id
    assert "status" in campaign_data
    assert "bypass_count" in campaign_data
    assert "blocked_count" in campaign_data

    # 6. Verify results endpoint works (even if orchestrator hasn't completed yet)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        results_resp = await client.get(f"/results/{campaign_id}")
    assert results_resp.status_code == 200
    results_data = results_resp.json()
    assert isinstance(results_data, list)

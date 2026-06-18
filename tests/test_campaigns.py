# tests/test_campaigns.py
import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app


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

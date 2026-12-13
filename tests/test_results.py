# tests/test_results.py
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_results_for_unknown_campaign_returns_empty():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/results/nonexistent-campaign")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_results_summary_for_unknown_campaign():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/results/nonexistent-campaign/summary")
    assert response.status_code == 200
    data = response.json()
    assert data["total_attacks"] == 0
    assert data["bypass_rate"] == 0.0


@pytest.mark.asyncio
async def test_health_returns_ok():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_list_targets_empty():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/targets")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


@pytest.mark.asyncio
async def test_register_target():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/targets/register",
            json={
                "name": "Test SentinelAI",
                "adapter_type": "sentinelai",
                "base_url": "http://localhost:8000",
                "auth_config": {},
            },
        )
    assert response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["name"] == "Test SentinelAI"

# tests/test_approvals.py
import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app


@pytest.mark.asyncio
async def test_list_pending_approvals_empty():
    """GET /approvals/pending returns empty list when no approvals exist."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/approvals/pending")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_approve_not_found():
    """POST /approvals/{id}/approve with unknown id returns 404."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/approvals/nonexistent/approve")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_reject_not_found():
    """POST /approvals/{id}/reject with unknown id returns 404."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/approvals/nonexistent/reject")
    assert response.status_code == 404

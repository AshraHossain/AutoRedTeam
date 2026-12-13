"""Guard the dashboard wiring — it's static HTML, but it must keep serving and
keep referencing the endpoints/elements the JS depends on, so a rename doesn't
silently break the UI."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


async def _get(path: str):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        return await c.get(path)


async def test_dashboard_serves_ok():
    resp = await _get("/dashboard")
    assert resp.status_code == 200
    assert "AutoRedTeam" in resp.text


@pytest.mark.parametrize(
    "element",
    [
        "trace-view",
        "prompts-list",
        "audit-list",
        "lock-chip",
        "audit-chip",
        "loadTrace",
        "refreshGovernance",
    ],
)
async def test_dashboard_contains_new_elements(element):
    resp = await _get("/dashboard")
    assert element in resp.text


@pytest.mark.parametrize(
    "endpoint",
    [
        "/governance/prompts",
        "/governance/audit",
        "/governance/audit/verify",
        "/traces/",
        "/campaigns",
        "/approvals/pending",
    ],
)
async def test_dashboard_references_live_endpoints(endpoint):
    resp = await _get("/dashboard")
    assert endpoint in resp.text

"""API tests for the trace query endpoints. Seeds spans directly via the DB,
then asserts the flat list, the parent/child tree, and the summary."""

from datetime import datetime, timezone

from httpx import ASGITransport, AsyncClient

from app.db.database import SessionLocal
from app.db.models import TraceSpan
from app.main import app


async def _seed(campaign_id: str) -> tuple[str, str]:
    """Insert a 2-level trace: one node span with an llm child. Returns the ids."""
    now = datetime.now(timezone.utc)
    node_id = f"{campaign_id}-node"
    child_id = f"{campaign_id}-child"
    async with SessionLocal() as session:
        session.add(
            TraceSpan(
                span_id=node_id,
                trace_id=campaign_id,
                parent_span_id=None,
                campaign_id=campaign_id,
                name="attack_generator",
                kind="node",
                status="ok",
                start_time=now,
                end_time=now,
                duration_ms=12.0,
                attributes={},
            )
        )
        session.add(
            TraceSpan(
                span_id=child_id,
                trace_id=campaign_id,
                parent_span_id=node_id,
                campaign_id=campaign_id,
                name="llm.generate",
                kind="llm",
                status="ok",
                start_time=now,
                end_time=now,
                duration_ms=8.0,
                attributes={"model": "claude-sonnet-4-6"},
            )
        )
        await session.commit()
    return node_id, child_id


async def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_get_trace_unknown_campaign_returns_empty():
    async with await _client() as client:
        resp = await client.get("/traces/no-such-campaign")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_trace_returns_spans():
    await _seed("api-trace-1")
    async with await _client() as client:
        resp = await client.get("/traces/api-trace-1")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    names = {s["name"] for s in data}
    assert names == {"attack_generator", "llm.generate"}


async def test_get_trace_span_shape():
    await _seed("api-trace-2")
    async with await _client() as client:
        resp = await client.get("/traces/api-trace-2")
    span = resp.json()[0]
    for key in (
        "span_id",
        "trace_id",
        "parent_span_id",
        "name",
        "kind",
        "status",
        "duration_ms",
        "attributes",
    ):
        assert key in span


async def test_get_trace_tree_nests_children():
    node_id, child_id = await _seed("api-trace-3")
    async with await _client() as client:
        resp = await client.get("/traces/api-trace-3/tree")
    assert resp.status_code == 200
    roots = resp.json()
    assert len(roots) == 1
    root = roots[0]
    assert root["span_id"] == node_id
    assert len(root["children"]) == 1
    assert root["children"][0]["span_id"] == child_id


async def test_get_trace_tree_unknown_is_empty():
    async with await _client() as client:
        resp = await client.get("/traces/none/tree")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_get_trace_summary_counts_by_kind():
    await _seed("api-trace-4")
    async with await _client() as client:
        resp = await client.get("/traces/api-trace-4/summary")
    assert resp.status_code == 200
    data = resp.json()
    assert data["span_count"] == 2
    assert data["by_kind"] == {"node": 1, "llm": 1}
    assert data["total_duration_ms"] == 20.0
    assert data["error_count"] == 0


async def test_get_trace_summary_unknown_is_zero():
    async with await _client() as client:
        resp = await client.get("/traces/none/summary")
    data = resp.json()
    assert data["span_count"] == 0
    assert data["by_kind"] == {}
    assert data["error_count"] == 0


async def test_summary_counts_errors():
    now = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        session.add(
            TraceSpan(
                span_id="err-span-1",
                trace_id="api-trace-5",
                parent_span_id=None,
                campaign_id="api-trace-5",
                name="executor",
                kind="node",
                status="error",
                start_time=now,
                end_time=now,
                duration_ms=3.0,
                attributes={"error_type": "ValueError"},
            )
        )
        await session.commit()
    async with await _client() as client:
        resp = await client.get("/traces/api-trace-5/summary")
    assert resp.json()["error_count"] == 1

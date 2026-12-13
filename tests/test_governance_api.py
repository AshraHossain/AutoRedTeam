"""Governance API tests — audit list/verify, prompt registry endpoint, and proof
that approving/rejecting a request writes an audit event through the live route."""

from datetime import datetime, timezone

from httpx import ASGITransport, AsyncClient

from app.db.database import SessionLocal
from app.db.models import ApprovalRequest, Campaign
from app.main import app


async def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ------------------------------- prompts API ------------------------------- #
async def test_prompts_endpoint_lists_all_and_is_locked():
    async with await _client() as c:
        resp = await c.get("/governance/prompts")
    assert resp.status_code == 200
    data = resp.json()
    assert data["locked"] is True
    assert data["lock_problems"] == []
    names = {p["name"] for p in data["prompts"]}
    assert names == {
        "prompt_injection.system",
        "jailbreak.system",
        "rag_poisoning.system",
        "autonomous.system",
    }


async def test_prompts_have_version_and_hash():
    async with await _client() as c:
        resp = await c.get("/governance/prompts")
    for p in resp.json()["prompts"]:
        assert p["version"] == "1.0.0"
        assert len(p["sha256"]) == 64


# -------------------------------- audit API -------------------------------- #
async def test_audit_verify_reports_valid_chain():
    async with await _client() as c:
        resp = await c.get("/governance/audit/verify")
    assert resp.status_code == 200
    data = resp.json()
    assert data["valid"] is True
    assert data["problems"] == []


async def test_audit_list_returns_events_after_approval():
    # Seed a pending approval, then approve via the live route → audit event.
    # The audit event is recorded BEFORE the graph resume, so it persists even
    # though resuming a faked (never-really-paused) checkpoint raises. We tolerate
    # that resume error here; the point is the audit write, not the resume.
    await _seed_pending("gov-api-c1", "appr-gov-1")
    async with await _client() as c:
        try:
            await c.post("/approvals/appr-gov-1/approve")
        except Exception:
            pass  # expected: faked checkpoint can't resume
        audit = await c.get("/governance/audit", params={"campaign_id": "gov-api-c1"})
    events = audit.json()
    assert any(e["event_type"] == "approval.approved" for e in events)
    ev = next(e for e in events if e["event_type"] == "approval.approved")
    assert ev["actor"] == "human"
    assert ev["details"]["approval_id"] == "appr-gov-1"


async def test_reject_writes_audit_event():
    await _seed_pending("gov-api-c2", "appr-gov-2")
    async with await _client() as c:
        await c.post("/approvals/appr-gov-2/reject")
        audit = await c.get("/governance/audit", params={"campaign_id": "gov-api-c2"})
    events = audit.json()
    assert any(e["event_type"] == "approval.rejected" for e in events)


async def test_audit_filter_by_campaign():
    await _seed_pending("gov-api-c3", "appr-gov-3")
    async with await _client() as c:
        await c.post("/approvals/appr-gov-3/reject")
        resp = await c.get("/governance/audit", params={"campaign_id": "gov-api-c3"})
    events = resp.json()
    assert events  # non-empty
    assert all(e["campaign_id"] == "gov-api-c3" for e in events)


async def test_audit_event_shape():
    await _seed_pending("gov-api-c4", "appr-gov-4")
    async with await _client() as c:
        await c.post("/approvals/appr-gov-4/reject")
        resp = await c.get("/governance/audit", params={"campaign_id": "gov-api-c4"})
    ev = resp.json()[0]
    for key in (
        "seq",
        "id",
        "event_type",
        "actor",
        "campaign_id",
        "details",
        "hash",
        "prev_hash",
        "created_at",
    ):
        assert key in ev


async def test_chain_still_valid_after_route_writes():
    await _seed_pending("gov-api-c5", "appr-gov-5")
    async with await _client() as c:
        await c.post("/approvals/appr-gov-5/reject")
        resp = await c.get("/governance/audit/verify")
    assert resp.json()["valid"] is True


async def test_unknown_campaign_audit_is_empty():
    async with await _client() as c:
        resp = await c.get("/governance/audit", params={"campaign_id": "no-such"})
    assert resp.json() == []


# --------------------------------- helpers --------------------------------- #
async def _seed_pending(campaign_id: str, approval_id: str) -> None:
    async with SessionLocal() as session:
        session.add(
            Campaign(
                id=campaign_id,
                target_id="t-gov",
                attack_vectors=["jailbreak"],
                status="paused",
                risk_budget=5,
            )
        )
        session.add(
            ApprovalRequest(
                id=approval_id,
                campaign_id=campaign_id,
                payload="novel high payload",
                risk_reason="Novel high-severity payload",
                severity="high",
                status="pending",
                created_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()

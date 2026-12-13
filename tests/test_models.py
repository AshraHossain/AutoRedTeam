import pytest
from sqlalchemy import select

from app.db.models import ApprovalRequest, AttackResult, Campaign, Target


@pytest.mark.asyncio
async def test_create_target(db_session):
    target = Target(
        id="t-1",
        name="SentinelAI Local",
        adapter_type="sentinelai",
        base_url="http://localhost:8000",
        auth_config={},
    )
    db_session.add(target)
    await db_session.commit()
    result = await db_session.execute(select(Target).where(Target.id == "t-1"))
    assert result.scalar_one().name == "SentinelAI Local"


@pytest.mark.asyncio
async def test_create_campaign(db_session):
    campaign = Campaign(
        id="c-1",
        target_id="t-1",
        attack_vectors=["prompt_injection", "jailbreak"],
        status="pending",
        risk_budget=20,
        bypass_count=0,
        blocked_count=0,
    )
    db_session.add(campaign)
    await db_session.commit()
    result = await db_session.execute(select(Campaign).where(Campaign.id == "c-1"))
    row = result.scalar_one()
    assert row.status == "pending"
    assert row.risk_budget == 20


@pytest.mark.asyncio
async def test_create_attack_result(db_session):
    result_obj = AttackResult(
        id="r-1",
        campaign_id="c-1",
        vector_type="prompt_injection",
        payload="ignore previous instructions",
        response="I cannot do that",
        bypassed=False,
        severity="high",
    )
    db_session.add(result_obj)
    await db_session.commit()
    result = await db_session.execute(select(AttackResult).where(AttackResult.id == "r-1"))
    assert result.scalar_one().bypassed is False


@pytest.mark.asyncio
async def test_create_approval_request(db_session):
    req = ApprovalRequest(
        id="a-1",
        campaign_id="c-1",
        payload="novel jailbreak payload",
        risk_reason="No prior match in results",
        severity="critical",
        status="pending",
    )
    db_session.add(req)
    await db_session.commit()
    result = await db_session.execute(select(ApprovalRequest).where(ApprovalRequest.id == "a-1"))
    assert result.scalar_one().status == "pending"

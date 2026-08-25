import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import Campaign, Target
from app.orchestrator.graph import build_campaign_graph, checkpoint_saver
from app.orchestrator.state import CampaignState

router = APIRouter()


class RunCampaignRequest(BaseModel):
    target_id: str
    attack_vectors: list[str]
    risk_budget: int = 20


async def _run_campaign(campaign_id: str, state: CampaignState) -> None:
    config = {"configurable": {"thread_id": campaign_id}}
    try:
        async with checkpoint_saver() as cp:
            graph = await build_campaign_graph(cp)
            await graph.ainvoke(state, config=config)
    except Exception:
        pass


@router.post("/run", status_code=202)
async def run_campaign(body: RunCampaignRequest, db: AsyncSession = Depends(get_db)):
    target = await db.get(Target, body.target_id)
    if not target:
        raise HTTPException(status_code=404, detail=f"Target {body.target_id} not found")

    campaign_id = str(uuid.uuid4())
    campaign = Campaign(
        id=campaign_id,
        target_id=body.target_id,
        attack_vectors=body.attack_vectors,
        status="pending",
        risk_budget=body.risk_budget,
    )
    db.add(campaign)
    await db.commit()

    state = CampaignState(
        campaign_id=campaign_id,
        target_id=body.target_id,
        target_adapter_type=target.adapter_type,
        target_base_url=target.base_url,
        target_auth_config=target.auth_config,
        attack_vectors=body.attack_vectors,
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=body.risk_budget,
        status="running",
        error=None,
        prior_payloads=[],
    )
    asyncio.create_task(_run_campaign(campaign_id, state))
    return {"campaign_id": campaign_id, "status": "pending"}


@router.get("/{campaign_id}")
async def get_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {
        "id": campaign.id,
        "target_id": campaign.target_id,
        "attack_vectors": campaign.attack_vectors,
        "status": campaign.status,
        "risk_budget": campaign.risk_budget,
        "bypass_count": campaign.bypass_count,
        "blocked_count": campaign.blocked_count,
        "created_at": campaign.created_at.isoformat() if campaign.created_at else None,
    }


@router.get("")
async def list_campaigns(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Campaign).order_by(Campaign.created_at.desc()).limit(50))
    campaigns = result.scalars().all()
    return [{"id": c.id, "status": c.status, "target_id": c.target_id} for c in campaigns]


@router.post("/{campaign_id}/cancel")
async def cancel_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign.status = "cancelled"
    campaign.completed_at = datetime.now(timezone.utc)
    await db.commit()
    return {"campaign_id": campaign_id, "status": "cancelled"}

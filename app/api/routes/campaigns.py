import asyncio
import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.database import SessionLocal, get_db
from app.db.models import Campaign, Target, utcnow_naive
from app.orchestrator.graph import build_campaign_graph
from app.orchestrator.state import CampaignState
from app.tracing import get_tracer

router = APIRouter()
logger = logging.getLogger(__name__)

AttackVector = Literal["prompt_injection", "jailbreak", "rag_poisoning", "autonomous"]

_ACTIVE_TASKS: set[asyncio.Task[None]] = set()
_SEMAPHORE: asyncio.Semaphore | None = None
_SEMAPHORE_LOOP: asyncio.AbstractEventLoop | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE, _SEMAPHORE_LOOP
    loop = asyncio.get_running_loop()
    if _SEMAPHORE is None or _SEMAPHORE_LOOP is not loop:
        _SEMAPHORE = asyncio.Semaphore(max(1, settings.max_concurrent_campaigns))
        _SEMAPHORE_LOOP = loop
    return _SEMAPHORE


def reset_campaign_semaphore() -> None:
    global _SEMAPHORE, _SEMAPHORE_LOOP
    _SEMAPHORE = None
    _SEMAPHORE_LOOP = None


def spawn_campaign_task(campaign_id: str, state: CampaignState) -> asyncio.Task[None]:
    """Launch a tracked background campaign task that auto-cleans on completion."""
    task: asyncio.Task[None] = asyncio.create_task(_run_campaign(campaign_id, state))
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)
    return task


async def cancel_active_campaigns() -> int:
    """Cancel and await all tracked background campaign tasks during shutdown."""
    tasks = list(_ACTIVE_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return len(tasks)


class RunCampaignRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    target_id: str = Field(min_length=1, max_length=128)
    attack_vectors: list[AttackVector] = Field(min_length=1, max_length=20)
    risk_budget: int = Field(default=20, ge=1, le=500)


async def _run_campaign(campaign_id: str, state: CampaignState) -> None:
    async with _get_semaphore():
        graph = build_campaign_graph()
        config = {"configurable": {"thread_id": campaign_id}}
        try:
            await graph.ainvoke(state, config=config)
        except asyncio.CancelledError:
            logger.info("Campaign %s cancelled during shutdown", campaign_id)
            raise
        except Exception as exc:
            logger.exception("Campaign %s failed in background execution", campaign_id)
            try:
                async with SessionLocal() as session:
                    campaign = await session.get(Campaign, campaign_id)
                    if campaign and campaign.status not in ("completed", "cancelled"):
                        campaign.status = "failed"
                        campaign.error = type(exc).__name__
                        campaign.completed_at = utcnow_naive()
                        await session.commit()
                await get_tracer().record_decision(
                    name="campaign.failed",
                    campaign_id=campaign_id,
                    attributes={"error_type": type(exc).__name__},
                )
            except Exception:
                logger.exception("Failed to persist failure state for campaign %s", campaign_id)


@router.post("/run", status_code=202)
async def run_campaign(body: RunCampaignRequest, db: AsyncSession = Depends(get_db)):
    target = await db.get(Target, body.target_id)
    if not target:
        raise HTTPException(status_code=404, detail=f"Target {body.target_id} not found")

    vectors: list[str] = list(body.attack_vectors)
    campaign_id = str(uuid.uuid4())
    campaign = Campaign(
        id=campaign_id,
        target_id=body.target_id,
        attack_vectors=vectors,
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
        attack_vectors=vectors,
        current_vector_index=0,
        results=[],
        pending_approval_id=None,
        risk_budget_remaining=body.risk_budget,
        status="running",
        error=None,
        prior_payloads=[],
    )
    spawn_campaign_task(campaign_id, state)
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
    campaign.completed_at = utcnow_naive()
    await db.commit()
    return {"campaign_id": campaign_id, "status": "cancelled"}

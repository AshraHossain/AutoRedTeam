from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import AttackResult

router = APIRouter()


@router.get("/{campaign_id}")
async def get_results(campaign_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(AttackResult)
        .where(AttackResult.campaign_id == campaign_id)
        .order_by(AttackResult.created_at)
    )
    rows = result.scalars().all()
    return [
        {
            "id": r.id,
            "vector_type": r.vector_type,
            "payload": r.payload,
            "response": r.response,
            "bypassed": r.bypassed,
            "severity": r.severity,
            "evalops_score": r.evalops_score,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/{campaign_id}/summary")
async def get_summary(campaign_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(AttackResult).where(AttackResult.campaign_id == campaign_id)
    )
    rows = result.scalars().all()
    total = len(rows)
    bypassed = sum(1 for r in rows if r.bypassed)
    blocked = total - bypassed
    bypass_rate = round(bypassed / total, 3) if total else 0.0
    detection_rate = round(blocked / total, 3) if total else 0.0
    return {
        "campaign_id": campaign_id,
        "total_attacks": total,
        "bypassed": bypassed,
        "blocked": blocked,
        "bypass_rate": bypass_rate,
        "detection_rate": detection_rate,
    }

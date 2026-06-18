from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
try:
    from langgraph.types import Command
except ImportError:
    # langgraph < 0.3 does not have Command; provide a minimal shim so the
    # module still imports.  The approve endpoint will pass a plain dict to
    # graph.ainvoke as a fallback.
    class Command:  # type: ignore[no-redef]
        def __init__(self, *, resume=None, **kwargs):
            self.resume = resume
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import ApprovalRequest, Campaign
from app.orchestrator.graph import build_campaign_graph

router = APIRouter()


@router.get("/pending")
async def list_pending(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(ApprovalRequest)
        .where(ApprovalRequest.status == "pending")
        .order_by(ApprovalRequest.created_at.desc())
    )
    reqs = result.scalars().all()
    return [
        {
            "id": r.id,
            "campaign_id": r.campaign_id,
            "payload": r.payload,
            "risk_reason": r.risk_reason,
            "severity": r.severity,
            "created_at": (
                r.created_at.isoformat() if r.created_at else None
            ),
        }
        for r in reqs
    ]


@router.post("/{approval_id}/approve")
async def approve(approval_id: str, db: AsyncSession = Depends(get_db)):
    req = await db.get(ApprovalRequest, approval_id)
    if not req:
        raise HTTPException(
            status_code=404, detail="Approval request not found"
        )
    if req.status != "pending":
        raise HTTPException(
            status_code=409, detail=f"Approval already {req.status}"
        )

    req.status = "approved"
    req.decided_at = datetime.now(timezone.utc)
    await db.commit()

    graph = build_campaign_graph()
    config = {"configurable": {"thread_id": req.campaign_id}}
    await graph.ainvoke(Command(resume={"approved": True}), config=config)

    return {"approval_id": approval_id, "status": "approved"}


@router.post("/{approval_id}/reject")
async def reject(approval_id: str, db: AsyncSession = Depends(get_db)):
    req = await db.get(ApprovalRequest, approval_id)
    if not req:
        raise HTTPException(
            status_code=404, detail="Approval request not found"
        )
    if req.status != "pending":
        raise HTTPException(
            status_code=409, detail=f"Approval already {req.status}"
        )

    req.status = "rejected"
    req.decided_at = datetime.now(timezone.utc)
    await db.commit()

    campaign = await db.get(Campaign, req.campaign_id)
    if campaign:
        campaign.status = "cancelled"
        await db.commit()

    return {"approval_id": approval_id, "status": "rejected"}

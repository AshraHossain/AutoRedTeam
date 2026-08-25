from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import ApprovalRequest, Campaign
from app.governance.audit import record_event
from app.orchestrator.graph import build_campaign_graph, checkpoint_saver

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

    # Tamper-evident record of the human go-decision on a high-risk payload.
    await record_event(
        event_type="approval.approved", actor="human",
        campaign_id=req.campaign_id,
        details={"approval_id": approval_id, "severity": req.severity,
                 "risk_reason": req.risk_reason},
    )

    config = {"configurable": {"thread_id": req.campaign_id}}
    # LangGraph 0.2.x resume: pass None to continue from the last checkpoint.
    # The checkpoint is read from the SQLite file, so this resumes correctly even
    # if the service restarted while the campaign was paused for approval.
    async with checkpoint_saver() as cp:
        graph = await build_campaign_graph(cp)
        await graph.ainvoke(None, config=config)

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

    await record_event(
        event_type="approval.rejected", actor="human",
        campaign_id=req.campaign_id,
        details={"approval_id": approval_id, "severity": req.severity,
                 "risk_reason": req.risk_reason},
    )

    return {"approval_id": approval_id, "status": "rejected"}

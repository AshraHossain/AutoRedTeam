"""Governance API — read the audit trail, verify its integrity, and inspect the
versioned prompt registry."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import AuditEvent
from app.governance.audit import verify_chain
from app.governance.prompts import all_prompts, verify_locks

router = APIRouter()


@router.get("/audit")
async def get_audit(campaign_id: str | None = None, db: AsyncSession = Depends(get_db)):
    stmt = select(AuditEvent).order_by(AuditEvent.seq)
    if campaign_id:
        stmt = stmt.where(AuditEvent.campaign_id == campaign_id)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        {
            "seq": r.seq,
            "id": r.id,
            "event_type": r.event_type,
            "actor": r.actor,
            "campaign_id": r.campaign_id,
            "details": r.details,
            "hash": r.hash,
            "prev_hash": r.prev_hash,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/audit/verify")
async def get_audit_verify():
    problems = await verify_chain()
    return {"valid": not problems, "problems": problems}


@router.get("/prompts")
async def get_prompts():
    broken = verify_locks()
    return {
        "locked": not broken,
        "lock_problems": broken,
        "prompts": [
            {"name": p.name, "version": p.version, "sha256": p.sha256}
            for p in all_prompts()
        ],
    }

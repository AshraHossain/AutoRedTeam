"""Trace query API — read the spans a campaign produced.

`GET /traces/{campaign_id}`        flat, time-ordered span list
`GET /traces/{campaign_id}/tree`   nested by parent_span_id (one root per node)
`GET /traces/{campaign_id}/summary` per-kind counts + total/error durations
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.db.models import TraceSpan

router = APIRouter()


def _serialize(s: TraceSpan) -> dict:
    return {
        "span_id": s.span_id,
        "trace_id": s.trace_id,
        "parent_span_id": s.parent_span_id,
        "name": s.name,
        "kind": s.kind,
        "status": s.status,
        "duration_ms": s.duration_ms,
        "attributes": s.attributes,
        "start_time": s.start_time.isoformat() if s.start_time else None,
        "end_time": s.end_time.isoformat() if s.end_time else None,
    }


async def _load(campaign_id: str, db: AsyncSession) -> list[TraceSpan]:
    result = await db.execute(
        select(TraceSpan)
        .where(TraceSpan.campaign_id == campaign_id)
        .order_by(TraceSpan.start_time)
    )
    return list(result.scalars().all())


@router.get("/{campaign_id}")
async def get_trace(campaign_id: str, db: AsyncSession = Depends(get_db)):
    return [_serialize(s) for s in await _load(campaign_id, db)]


@router.get("/{campaign_id}/tree")
async def get_trace_tree(campaign_id: str, db: AsyncSession = Depends(get_db)):
    spans = await _load(campaign_id, db)
    nodes = {s.span_id: {**_serialize(s), "children": []} for s in spans}
    roots = []
    for s in spans:
        node = nodes[s.span_id]
        parent = nodes.get(s.parent_span_id) if s.parent_span_id else None
        if parent is not None:
            parent["children"].append(node)
        else:
            roots.append(node)
    return roots


@router.get("/{campaign_id}/summary")
async def get_trace_summary(campaign_id: str, db: AsyncSession = Depends(get_db)):
    spans = await _load(campaign_id, db)
    by_kind: dict[str, int] = {}
    total_ms = 0.0
    error_count = 0
    for s in spans:
        by_kind[s.kind] = by_kind.get(s.kind, 0) + 1
        total_ms += s.duration_ms or 0.0
        if s.status == "error":
            error_count += 1
    return {
        "campaign_id": campaign_id,
        "span_count": len(spans),
        "by_kind": by_kind,
        "total_duration_ms": round(total_ms, 3),
        "error_count": error_count,
    }

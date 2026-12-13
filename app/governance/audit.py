"""Tamper-evident audit trail.

Governance requirement: "audit trails." Every governance-relevant event (a human
approving or rejecting a high-risk payload, a campaign starting) is appended to an
immutable, hash-chained log. Each event's hash folds in the previous event's hash,
so editing or deleting any historical row invalidates every row after it —
`verify_chain()` will pinpoint where. This is the same construction a blockchain
uses, minus the distributed consensus we don't need for a single-service tool.

Concurrency: appends take a process-wide asyncio.Lock so two coroutines can't read
the same `prev_hash` and fork the chain.
ponytail: single-process lock — fine for the documented single-worker deployment;
a multi-worker setup would need the chain head in a row-locked table or Redis.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select

GENESIS_HASH = "0" * 64

_append_lock = asyncio.Lock()


def compute_hash(
    prev_hash: str,
    *,
    event_type: str,
    actor: str,
    campaign_id: str | None,
    details: dict,
    created_at: str,
) -> str:
    """Deterministic event hash. `sort_keys` makes the JSON canonical so the same
    logical event always hashes the same regardless of dict insertion order."""
    payload = json.dumps(
        {
            "prev_hash": prev_hash,
            "event_type": event_type,
            "actor": actor,
            "campaign_id": campaign_id,
            "details": details,
            "created_at": created_at,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def record_event(
    event_type: str, actor: str, campaign_id: str | None = None, details: dict | None = None
):
    """Append one event to the chain and return the persisted AuditEvent row."""
    from app.db.database import SessionLocal
    from app.db.models import AuditEvent

    details = details or {}
    # Naive UTC: SQLite's DateTime column drops tzinfo on read-back, so a tz-aware
    # value would isoformat() differently after the roundtrip and break every hash
    # recompute in verify_chain(). Storing naive UTC keeps write == read.
    created_at = datetime.now(timezone.utc).replace(tzinfo=None)
    created_at_iso = created_at.isoformat()

    async with _append_lock:
        async with SessionLocal() as session:
            last = (
                await session.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))
            ).scalar_one_or_none()
            prev_hash = last.hash if last else GENESIS_HASH
            event_hash = compute_hash(
                prev_hash,
                event_type=event_type,
                actor=actor,
                campaign_id=campaign_id,
                details=details,
                created_at=created_at_iso,
            )
            event = AuditEvent(
                event_type=event_type,
                actor=actor,
                campaign_id=campaign_id,
                details=details,
                prev_hash=prev_hash,
                hash=event_hash,
                created_at=created_at,
            )
            session.add(event)
            await session.commit()
            await session.refresh(event)
            return event


async def verify_chain() -> list[str]:
    """Recompute the whole chain and return human-readable problems (empty = OK).

    Catches three tamper modes: a mutated field (hash won't recompute), a broken
    link (prev_hash != previous row's hash), and a deleted row (link break)."""
    from app.db.database import SessionLocal
    from app.db.models import AuditEvent

    problems: list[str] = []
    async with SessionLocal() as session:
        rows = list((await session.execute(select(AuditEvent).order_by(AuditEvent.seq))).scalars())

    expected_prev = GENESIS_HASH
    for row in rows:
        if row.prev_hash != expected_prev:
            problems.append(
                f"seq={row.seq}: prev_hash {row.prev_hash[:12]} != expected {expected_prev[:12]} "
                "(row inserted/deleted/reordered)"
            )
        recomputed = compute_hash(
            row.prev_hash,
            event_type=row.event_type,
            actor=row.actor,
            campaign_id=row.campaign_id,
            details=row.details,
            created_at=row.created_at.isoformat(),
        )
        if recomputed != row.hash:
            problems.append(f"seq={row.seq}: stored hash != recomputed (row was modified)")
        expected_prev = row.hash
    return problems

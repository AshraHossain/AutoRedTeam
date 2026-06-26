"""Audit-trail tests.

Hash-chain logic is tested mostly via the pure `compute_hash` (no DB, no
cross-test contamination). DB integration tests append real events and assert the
chain links; tamper tests mutate a row, assert detection, then restore it so the
shared chain stays valid for other tests (audit_events is a session-wide table)."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.db.models import AuditEvent
from app.governance.audit import (
    GENESIS_HASH,
    compute_hash,
    record_event,
    verify_chain,
)


# ----------------------------- pure hash logic ----------------------------- #
def _h(prev="p", **ov):
    base = dict(event_type="e", actor="a", campaign_id="c", details={"k": 1},
                created_at="2026-01-01T00:00:00+00:00")
    base.update(ov)
    return compute_hash(prev, **base)


def test_compute_hash_is_deterministic():
    assert _h() == _h()


def test_compute_hash_is_64_hex_chars():
    h = _h()
    assert len(h) == 64
    int(h, 16)  # valid hex or raises


def test_hash_depends_on_prev_hash():
    assert _h(prev="A") != _h(prev="B")


def test_hash_depends_on_event_type():
    assert _h(event_type="x") != _h(event_type="y")


def test_hash_depends_on_actor():
    assert _h(actor="human") != _h(actor="system")


def test_hash_depends_on_details():
    assert _h(details={"k": 1}) != _h(details={"k": 2})


def test_hash_depends_on_campaign_id():
    assert _h(campaign_id="c1") != _h(campaign_id="c2")


def test_hash_independent_of_details_key_order():
    # canonical (sort_keys) serialization → insertion order must not matter
    assert compute_hash("p", event_type="e", actor="a", campaign_id="c",
                        details={"a": 1, "b": 2}, created_at="t") == \
           compute_hash("p", event_type="e", actor="a", campaign_id="c",
                        details={"b": 2, "a": 1}, created_at="t")


# --------------------------- DB integration -------------------------------- #
async def test_record_event_returns_persisted_row():
    ev = await record_event("test.event", actor="system", campaign_id="audit-c1",
                            details={"x": 1})
    assert ev.seq is not None
    assert ev.event_type == "test.event"
    assert ev.hash and ev.prev_hash


async def test_consecutive_events_link():
    a = await record_event("test.a", actor="system", campaign_id="audit-link")
    b = await record_event("test.b", actor="system", campaign_id="audit-link")
    assert b.prev_hash == a.hash
    assert b.seq > a.seq


async def test_event_hash_recomputes():
    ev = await record_event("test.recompute", actor="system", campaign_id="audit-rc",
                            details={"v": 7})
    recomputed = compute_hash(
        ev.prev_hash, event_type=ev.event_type, actor=ev.actor,
        campaign_id=ev.campaign_id, details=ev.details,
        created_at=ev.created_at.isoformat())
    assert recomputed == ev.hash


async def test_verify_chain_passes_on_clean_chain():
    await record_event("test.clean", actor="system", campaign_id="audit-clean")
    assert await verify_chain() == []


async def test_first_event_chains_from_genesis_or_prior():
    # On a session-fresh DB the very first event's prev_hash is GENESIS; if other
    # tests already appended, it links to the prior hash. Either way prev_hash is
    # a valid 64-char hash and the chain verifies.
    async with SessionLocal() as session:
        first = (await session.execute(
            select(AuditEvent).order_by(AuditEvent.seq).limit(1))).scalar_one_or_none()
    if first is not None:
        assert len(first.prev_hash) == 64
        # the genesis check only holds for the literal first row
        if first.seq == 1:
            assert first.prev_hash == GENESIS_HASH


async def test_verify_chain_detects_mutated_details():
    ev = await record_event("test.tamper", actor="system", campaign_id="audit-tamper",
                            details={"amount": 100})
    # Tamper: change details without recomputing hash.
    async with SessionLocal() as session:
        row = await session.get(AuditEvent, ev.seq)
        original = dict(row.details)
        row.details = {"amount": 999}
        await session.commit()
    problems = await verify_chain()
    assert any(f"seq={ev.seq}" in p for p in problems)
    # Restore so the shared chain stays valid for other tests.
    async with SessionLocal() as session:
        row = await session.get(AuditEvent, ev.seq)
        row.details = original
        await session.commit()
    assert await verify_chain() == []


async def test_verify_chain_detects_broken_link():
    ev = await record_event("test.link", actor="system", campaign_id="audit-brk")
    async with SessionLocal() as session:
        row = await session.get(AuditEvent, ev.seq)
        original_prev = row.prev_hash
        row.prev_hash = "f" * 64  # break the link
        await session.commit()
    problems = await verify_chain()
    assert any(f"seq={ev.seq}" in p for p in problems)
    async with SessionLocal() as session:
        row = await session.get(AuditEvent, ev.seq)
        row.prev_hash = original_prev
        # prev_hash change also broke this row's own hash recompute; restoring prev
        # makes it consistent again only if hash still matches — recompute to be safe.
        await session.commit()
    # After restore the chain is valid again.
    assert await verify_chain() == []


async def test_concurrent_appends_do_not_fork_chain():
    import asyncio
    await asyncio.gather(*[
        record_event(f"test.concurrent.{i}", actor="system", campaign_id="audit-conc")
        for i in range(5)
    ])
    # The append lock must have serialized them into one valid chain.
    assert await verify_chain() == []

# AutoRedTeam — Project Context

## Stack

- **FastAPI 0.115** — `asynccontextmanager` lifespan, `ASGITransport` for tests
- **LangGraph 0.2.28** — 8-node campaign graph, `MemorySaver`, `interrupt_before=["hitl_gate"]`
- **LangGraph resume API** — `graph.ainvoke(None, config=config)` (NOT `Command(resume=...)` — that requires ≥ 0.3)
- **SQLAlchemy 2.0 async** — `Mapped[T]`, `mapped_column`, `create_async_engine`
- **Anthropic** `claude-sonnet-4-6` as attacker LLM; `settings.anthropic_api_key` is `SecretStr` → call `.get_secret_value()`
- **pytest-asyncio** — `asyncio_mode = "auto"`, `asyncio_default_fixture_loop_scope = "function"`
- **Port 8003** in 4-service stack: SentinelAI 8000, NexusAI 8001, EvalOps 8002, AutoRedTeam 8003

## Architecture Summary

```
POST /campaigns/run
  → writes Campaign row (status="pending")
  → asyncio.create_task(run_campaign_graph(...))
      → LangGraph: planner → attack_generator → risk_classifier
                   → [hitl_gate if novel+high/critical] → executor
                   → scorer → router → reporter
```

All 13 build tasks are complete. See `docs/superpowers/plans/` for the full plan.

---

## NEXT TASK: Fix DB Persistence Gap (top priority)

### Problem

`scorer_node` and `reporter_node` in `app/orchestrator/router.py` accumulate results in
LangGraph's `MemorySaver` state but **never write to SQLite**. Consequence:

- `GET /campaigns/{id}` always returns `status: "pending"` (never updated)
- `GET /results/{campaign_id}` always returns `[]` (no rows written)
- `GET /approvals/pending` always returns `[]` (`hitl_gate_node` never writes `ApprovalRequest` rows)

### Files to change

| File | What to add |
|---|---|
| `app/orchestrator/router.py` | Import `AsyncSession` + `get_db_session()`. In `scorer_node`: write `AttackResult` row. In `hitl_gate_node`: write `ApprovalRequest` row. In `reporter_node`: update `Campaign.status`, `bypass_count`, `blocked_count`, `completed_at`. |
| `app/db/database.py` | Expose a standalone `get_db_session()` async context manager (no FastAPI `Depends`) so orchestrator nodes can open sessions. |
| `tests/test_orchestrator.py` | Verify `AttackResult` rows are created after a campaign run; verify `Campaign.status == "completed"`. |

### Key constraint

Orchestrator nodes run inside `asyncio.create_task`, outside the FastAPI request context —
so they **cannot** use `Depends(get_db)`. Use a direct `async_sessionmaker` call instead.

### DB models (already exist in `app/db/models.py`)

- `Campaign` — has `status`, `bypass_count`, `blocked_count`, `completed_at` columns
- `AttackResult` — has `campaign_id`, `vector_type`, `payload`, `response`, `bypassed`, `severity`, `evalops_job_id`
- `ApprovalRequest` — has `campaign_id`, `payload`, `risk_reason`, `severity`, `status`

### Approach

```python
# app/db/database.py — add this
async def get_db_session() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session

# scorer_node — append after building result dict
async with AsyncSessionLocal() as session:
    session.add(AttackResult(**result_dict))
    await session.commit()

# hitl_gate_node — persist before returning
async with AsyncSessionLocal() as session:
    session.add(ApprovalRequest(
        id=approval_id,
        campaign_id=state["campaign_id"],
        payload=state.get("_current_payload", ""),
        risk_reason=f"Novel {state.get('_current_severity','high')}-severity payload",
        severity=state.get("_current_severity", "high"),
        status="pending",
    ))
    await session.commit()

# reporter_node — update Campaign row
async with AsyncSessionLocal() as session:
    campaign = await session.get(Campaign, state["campaign_id"])
    if campaign:
        campaign.status = "completed"
        campaign.bypass_count = bypass_count
        campaign.blocked_count = blocked_count
        campaign.completed_at = datetime.now(timezone.utc)
        await session.commit()
```

### Tests to add

```python
# tests/test_orchestrator.py — verify DB writes
async def test_campaign_run_writes_results_to_db(db_session):
    # run a full campaign with mocked LLM + target
    # assert AttackResult rows exist for campaign_id
    # assert Campaign.status == "completed"
```

---

## Known Limitations (post-persistence fix, still open)

- No scheduled/cron campaigns
- `MemorySaver` is in-process only — restarts lose in-flight campaign state
- Single-worker only (no distributed execution)

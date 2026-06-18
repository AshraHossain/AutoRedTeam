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

## ✅ COMPLETED: DB Persistence Gap Fixed

### What was implemented

- **scorer_node** now writes `AttackResult` rows to DB after computing each attack
- **reporter_node** now updates `Campaign` row with `status="completed"`, `bypass_count`, `blocked_count`, `completed_at`
- **hitl_gate_node** now writes `ApprovalRequest` rows when novel high/critical payloads trigger gate
- All nodes use `SessionLocal()` directly since they run in `asyncio.create_task` (outside request context)

### Files changed

- `app/orchestrator/router.py` — Added DB writes to three orchestrator nodes (scorer, reporter, hitl_gate)
- `tests/test_orchestrator.py` — Added `test_campaign_graph_persists_results_to_db()` to verify persistence
- `tests/test_campaigns.py` — Added `test_campaign_persistence_flow()` for E2E validation

### Results

- `GET /campaigns/{id}` now returns the actual status (pending → running → completed)
- `GET /results/{campaign_id}` now returns `AttackResult` rows from the database
- `GET /approvals/pending` now returns `ApprovalRequest` rows when HITL gate is triggered
- Dashboard can display live campaign data with persistence

### Commits

- `c57e1de` — feat(orchestrator): wire DB persistence to orchestrator nodes
- `5e5a667` — test(e2e): add smoke test for campaign persistence flow

---

## NEXT STEPS (post-persistence fix)

### 1. Portfolio Integration Smoke Test
Register SentinelAI as a target, fire a small campaign (risk_budget=3), and verify:
- Results appear in `/results/{campaign_id}` endpoint
- Dashboard displays campaign data and doesn't error on refresh
- Campaign status transitions from "pending" to "completed"

Steps:
```bash
# 1. Start all 4 services with Docker Compose
cd docker
ANTHROPIC_API_KEY=sk-ant-... docker compose up --build

# 2. Register SentinelAI target
curl -X POST http://localhost:8003/targets/register \
  -H "Content-Type: application/json" \
  -d '{"name": "SentinelAI", "adapter_type": "sentinelai", "base_url": "http://localhost:8000", "auth_config": {}}'

# 3. Launch campaign
curl -X POST http://localhost:8003/campaigns/run \
  -H "Content-Type: application/json" \
  -d '{"target_id": "<TARGET_ID>", "attack_vectors": ["prompt_injection"], "risk_budget": 3}'

# 4. Verify results and dashboard
curl http://localhost:8003/results/<CAMPAIGN_ID>
open http://localhost:8003/dashboard
```

### 2. HITL Approval Gate Testing
Trigger the HITL gate with a novel high-severity payload and verify:
- `POST /approvals/{id}/approve` resumes the campaign
- `POST /approvals/{id}/reject` cancels it cleanly
- Approval decisions are logged in `ApprovalRequest` rows

### 3. Production-Ready Checklist
- [ ] All tests pass (pytest tests/)
- [ ] Code handles session cleanup on error
- [ ] Concurrent campaigns don't share sessions
- [ ] CI/CD pipeline validates persistence layer (GitHub Actions)

## Known Limitations (post-persistence fix, still open)

- No scheduled/cron campaigns
- `MemorySaver` is in-process only — restarts lose in-flight campaign state
- Single-worker only (no distributed execution)
- `ApprovalRequest` rows must be manually cleaned up after decide (no auto-TTL)

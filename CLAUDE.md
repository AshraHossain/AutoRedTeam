# AutoRedTeam — Project Context

## Framework conventions

This repo follows the SuperClaude Framework structure:

- **`PLANNING.md`** — architecture summary, module map, extension points, status.
  Quick-orientation entry point.
- **`TASK.md`** — in-progress work and backlog. Source of truth for module
  status is `PLANNING.md`'s "Status" checklist.
- **`plugins/README.md`** — the attack-agent-as-plugin contract
  (documentation only; agents themselves live in `app/agents/`).
- Dependency management is **UV-based** (`pyproject.toml` + `uv.lock`) — use
  `uv sync` / `uv run`, not raw `pip install` + `python`, for anything you
  expect to be reproducible.

## Stack

- **FastAPI 0.115** — `asynccontextmanager` lifespan, `ASGITransport` for tests
- **LangGraph 0.2.28** — 8-node campaign graph, `AsyncSqliteSaver` (durable, per-request; `MemorySaver` fallback when no checkpointer is passed), `interrupt_before=["hitl_gate"]`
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

## Production-readiness phases (post-build)

The platform build is done; these phases make the agent production-ready.

- **Phase 1 — Evals ✅** `app/evals/`. Ground-truth precision/recall/F1 over three
  *deterministic* decisions: detection (`classify_raw`), escalation
  (`should_escalate`), novelty (`_is_novel`). 54 hand-labeled golden cases +
  frozen `baseline.json` regression gate + `python -m app.evals.run` CLI (exits 1
  on regression). Severity is deliberately excluded (LLM-nondeterministic).
  Honest blind-spots documented in `tests/test_evals_limitations.py`.
  Stdlib-only metrics — no scikit-learn. **+100 tests (42 → 142).**
- **Phase 2 — Tracing ✅** `app/tracing/` + `TraceSpan` model + `/traces` API.
  OTel-shaped async span recorder (trace_id/span_id/parent_span_id/attributes),
  contextvar-based parent propagation (concurrency-safe). `@traced_node` decorates
  all 8 nodes; LLM call, target tool call, and both routing decisions get their own
  spans. Persisted to DB, queryable flat / as a tree / summarized. Not full OTel —
  a self-contained DB sink (emit-swap to export later). **+52 tests (142 → 194).**
- **Phase 3 — Governance ✅** `app/governance/` + `/governance` API.
  (1) **Audit trail** — append-only, hash-chained `AuditEvent` (each hash folds in
  the prev hash → tamper-evident); `verify_chain()` pinpoints any mutated/deleted
  row; wired into approve/reject. (2) **Prompt versioning** — `PromptRegistry` is the
  single source of truth for all 4 agent system prompts (agents now import from it);
  a sha256 lockfile + `verify_locks()` fails if text drifts without a version bump.
  (3) **Model-upgrade gate** — `evaluate_upgrade()` reuses the Phase-1 baseline to
  block any candidate model/prompt that regresses; `python -m app.governance.model_upgrade`.
  **+55 tests (194 → 249).**
  - Bug caught by tests: tz-aware datetime broke hash recompute after SQLite
    roundtrip (drops tzinfo) — fixed by storing naive UTC.
  - Circular import avoided: `governance/__init__` does NOT import `model_upgrade`
    (it pulls the eval→orchestrator→agents chain; agents import governance.prompts).

**All 5 production-readiness pillars now covered:** evals (P1), tracing (P2),
data foundation (DB + datasets across P1–P3), orchestration/routing/escalation
(existing LangGraph + HITL), governance (P3). Test count: 42 → 249.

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

## ✅ COMPLETED: E2E Smoke Test + Live HITL Bug Fixes

A self-contained Docker smoke test (`docker/smoke/`) now verifies the full flow
with no real LLM key and no peer services. Building it surfaced **two live-flow
bugs that the unit tests masked** (the tests reused a single graph object):

1. **HITL approval was never discoverable.** `ApprovalRequest` was written in
   `hitl_gate_node`, but the graph is compiled `interrupt_before=["hitl_gate"]`,
   so that node only runs *after* approval. The pending row never existed at
   pause time → `GET /approvals/pending` returned `[]` → campaign hung forever.
   **Fix:** write the row in `risk_classifier_node` (runs before the interrupt).

2. **Approval could never resume the campaign.** `campaigns.py` (fire) and
   `approvals.py` (resume) each built a graph with its own `MemorySaver`, so
   `ainvoke(None)` on resume found no checkpoint → `EmptyInputError` (HTTP 500).
   **Fix:** single process-wide `MemorySaver` shared by all
   `build_campaign_graph()` calls (`app/orchestrator/graph.py`).

Also added `MockProvider` (`LLM_PROVIDER=mock`) for deterministic, free runs, and
a clean-slate DB reset per pytest session in `conftest.py`.

Run the smoke test:
```bash
docker compose -f docker/smoke/docker-compose.smoke.yml up --build \
  --abort-on-container-exit --exit-code-from smoke-runner
# → smoke-runner exits 0 = PASS
```

Verified PASS both locally and in Docker. See `docker/smoke/README.md`.

### Still open
- [ ] Live 4-service portfolio run (SentinelAI/NexusAI/EvalOps reachable) — the
      smoke test stands in with a mock target + mock LLM, so this is now
      optional validation rather than a blocker.
- [ ] CI job that runs the smoke compose on PRs.

## Known Limitations (still open)

- No scheduled/cron campaigns
- `MemorySaver` is in-process only — a restart still loses in-flight (paused)
  campaign state. Persisted rows survive; a paused HITL campaign cannot be
  resumed after a restart. (A `SqliteSaver` checkpointer would close this gap.)
- Single-worker only (no distributed execution); the shared in-process
  checkpointer does not span workers.
- `ApprovalRequest` rows must be manually cleaned up after decide (no auto-TTL)

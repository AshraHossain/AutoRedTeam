# AutoRedTeam (AgentForce) — Repo Agent Instructions

> Canonical repo instructions for `claude`, `agy`, `gemini`, and `codex` (`CLAUDE.md` and `GEMINI.md` symlink here).
> Inherits global workflow and engineering rules from `~/.agents/AGENTS.md` and `~/.agents/PARTNERSHIP_PROTOCOL.md`.

## Source of Truth
- **Plan & Architecture:** [PLANNING.md](PLANNING.md); historical build plan in `docs/superpowers/plans/` (gitignored)
- **Knowledge Graph:** `graphify-out/GRAPH_REPORT.md` (refresh via `/graphify` at session start, after 3+ file changes, and before commits)
- **Partnership Contract:** `~/.agents/PARTNERSHIP_PROTOCOL.md`

## Repo Commands
- **Install:** `pip install -r requirements.txt` *(future target: `uv` + `pyproject.toml` + `uv.lock`)*
- **Dev / Run:** `uvicorn app.main:app --port 8003 --reload`
- **Lint & Format:** `ruff check app tests && black --check app tests`
- **Typecheck:** `mypy app` *(or Pyright LSP)*
- **Test (offline, ≥80% cov):** `pytest tests/ -v --cov=app --cov-report=term-missing` *(uses `LLM_PROVIDER=mock` / fakes — no live LLM calls)*
- **Eval Regression Gate:** `python -m app.evals.run` *(exits 1 on regression against frozen `app/evals/baseline.json`)*
- **Model/Prompt Upgrade Gate:** `python -m app.governance.model_upgrade`
- **Docker E2E Smoke Test:**
  ```bash
  docker compose -f docker/smoke/docker-compose.smoke.yml up --build \
    --abort-on-container-exit --exit-code-from smoke-runner
  ```

## Cross-Agent Standards & Repo Guardrails
- **Planning & Commits:** Start non-trivial changes in Plan Mode (`/gsd-plan` + `PLANNING.md` update + explicit user approval). Use Conventional Commits (`feat|fix|test|refactor|docs|chore|perf|ci(scope): description`).
- **Release Gates:** Before claiming done/merge/push, run `enterprise-release-gates` (`ruff`, `black`, `mypy`, `pytest --cov=app`, `python -m app.evals.run`, prompt lock verification) after the final edit; max 3 fix cycles, never lower thresholds or delete tests, report unrun checks as `not verified`.
- **Immutability & Boundary Validation:** Use frozen Pydantic (`ConfigDict(frozen=True)`) or `@dataclass(frozen=True)` for DTOs and request/response schemas (including `AttackPayload`, `TargetResponse`, API models). Validate external inputs at route boundaries (URL schemes/hosts, allowed `attack_vectors`, bounded `risk_budget`, regex safety). Never leak stack traces or secrets.
- **Deterministic Core vs. AI Layer:** Keep detection (`classify_raw`), escalation (`should_escalate`), novelty (`_is_novel`), and binary metrics in pure Python — never in LLM prompts. Any prompt edit requires bumping version + lock hash in `app/governance/prompts.py` (`verify_locks()`).
- **Reliability & Bounded Loops:** Enforce explicit timeouts, bounded retries (max 3 kill switch with backoff), fallback paths, circuit breakers, and token/latency budgets on LLM providers (`app/llm/`), target adapters (`app/targets/`), and `EvalOpsClient`. Never swallow background task exceptions (`except Exception: pass`); record failure state and trace error spans.
- **HITL & Audit Integrity:** High-risk/novel actions must remain gated by HITL (`risk_classifier_node` writes `ApprovalRequest` before `interrupt_before=["hitl_gate"]`) and logged to the tamper-evident hash-chained `AuditEvent` trail (`verify_chain()`).
- **Docker Guardrails:** Pin base image tag/digest, use multi-stage builds, run as non-root `USER`, maintain `.dockerignore`, include `HEALTHCHECK`, and never bake secrets into layers.
- **Documentation Parity:** Keep `README.md` (including dual Mermaid diagrams per `enterprise-readme-architecture`: Layered System Architecture `flowchart LR` + End-to-End Request Sequence `sequenceDiagram`), `PLANNING.md`, and `AGENTS.md` in sync with actual endpoints, test counts, and features.
- **Do Not Touch / Private Artifacts:** `Notes.md`, `graphify-out/`, `.superpowers/`, and `docs/superpowers/` are gitignored; back up existing configs (`*.bak`) before destructive overwrites.

## Relevant Skills (`~/.agents/skills/`)
- `graphify` — knowledge graph checkpoints (`/graphify`, `/graphify query`)
- `enterprise-release-gates` — evidence-backed pre-merge/release verification
- `enterprise-readme-architecture` — dual Mermaid architecture + sequence diagrams
- `core-workflow` & `verification-loop` — structured execution and lint/type/test/eval loops
- `rag-and-agent-architecture`, `langgraph-human-in-the-loop`, `langgraph-persistence` — orchestrator, HITL, checkpointer patterns
- `eval-harness`, `eval-engineering`, `python-patterns`, `python-testing`, `docker-patterns`, `security-review`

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

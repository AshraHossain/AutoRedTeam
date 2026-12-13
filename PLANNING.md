# PLANNING.md — AutoRedTeam (AgentForce)

> Source of truth for goals, scope, architecture, milestones, known gaps, and definition of done.
> Keep in sync with code, [README.md](README.md), [AGENTS.md](AGENTS.md), and [graphify-out/GRAPH_REPORT.md](graphify-out/GRAPH_REPORT.md).

## 1. Goals & Problem Statement

- **Objective:** Autonomous AI red-teaming service (port `8003`) in a 4-service portfolio stack (SentinelAI `8000`, NexusAI `8001`, EvalOps `8002`, AutoRedTeam `8003`). Generates adversarial prompts across 4 attack vectors (`prompt_injection`, `jailbreak`, `rag_poisoning`, `autonomous`), gates novel high/critical payloads behind human-in-the-loop (HITL) approval, scores findings via EvalOps, and provides full observability (traces) and governance (tamper-evident audit trail, prompt version locks, model-upgrade regression gate).
- **Success Metrics:**
  - Deterministic eval baseline (`app/evals/baseline.json`, 54 golden cases): `Precision = 1.0`, `Recall = 1.0`, `F1 = 1.0` across Detection (22 cases), Escalation (18 cases), and Novelty (14 cases) with zero regressions (`python -m app.evals.run`).
  - Offline test coverage `>= 80%` (`pytest tests/ --cov=app --cov-fail-under=80`) with zero live LLM or network calls in the default suite.
  - Static verification green: `ruff check app tests`, `black --check app tests`, `mypy app`, `verify_locks()`, and `verify_chain()`.
  - Self-contained Docker E2E smoke test (`docker/smoke/docker-compose.smoke.yml`) exits `0`.

## 2. Scope & Non-Goals

- **In Scope (Delivered + Active Hardening):**
  - 8-node LangGraph campaign orchestrator (`planner -> attack_generator -> risk_classifier -> [hitl_gate] -> executor -> scorer -> router -> reporter`) with HITL pause/resume.
  - 4 attack agents backed by provider-agnostic LLM interface (`AnthropicProvider`, `OllamaProvider`, `MockProvider`).
  - 3 target adapters (`SentinelAITarget`, `NexusAITarget`, `GenericHTTPTarget`) + non-blocking `EvalOpsClient`.
  - Phase 1 Deterministic Evals (`app/evals/`), Phase 2 OTel-shaped DB Tracing (`app/tracing/`, `/traces`), Phase 3 Governance (`app/governance/`, `/governance`).
  - Vanilla-JS live dashboard (`/dashboard`), Prometheus `/metrics`, and Docker smoke test (`docker/smoke/`).
  - Active hardening scope (M5–M6 below): frozen DTOs & boundary validation, bounded retries/timeouts/circuit breakers, CI & Docker hardening, `uv` packaging, `README.md` parity, and `AsyncSqliteSaver` persistence.
- **Non-Goals (Current Release):**
  - Multi-worker / distributed campaign execution across processes.
  - Scheduled / cron-triggered recurring campaigns.
  - LLM-as-a-judge severity grading in the deterministic regression gate (deliberately excluded to prevent nondeterministic drift).
  - Full external OpenTelemetry collector stack (DB sink keeps OTel span shape so export is a future emit-function swap).

## 3. Architecture

- **Stack:** Python 3.11+, FastAPI `0.115.0`, LangGraph `0.2.28` (`graph.ainvoke(None, config)` resume API), SQLAlchemy `2.0.35` async (`aiosqlite`), Pydantic `2.9.2`, Anthropic (`claude-sonnet-4-6`) / Ollama / Mock LLM providers, Prometheus client, pytest-asyncio (`249` tests).
- **Knowledge Graph:** `graphify-out/GRAPH_REPORT.md` — `605` nodes, `1,461` edges, `31` communities (refresh via `/graphify` after sizable work and before commits). Core god nodes: `Tracer`, `Span`, `AttackPayload`, `build_campaign_graph()`, `evaluate_binary()`, `CampaignState`.

### 3.1 Layered System Architecture

```mermaid
flowchart LR
    subgraph Client["Client & CI Surface"]
        UI["Live Dashboard (/dashboard)"]
        API_C["REST / Smoke Runner"]
        EV["Eval & Upgrade Gates (CLI)"]
    end

    subgraph Edge["API Routes & Boundary Validation"]
        R_CAMP["Campaigns & Targets Routes"]
        R_HITL["Approvals (HITL) Route"]
        R_OBS["Results, Traces, Governance, Health"]
    end

    subgraph Core["Deterministic Pure Core & Orchestration"]
        GRAPH["LangGraph 8-Node Campaign Graph"]
        PURE["Pure Rules: classify_raw, should_escalate, _is_novel"]
        GOV["PromptRegistry Locks & Hash-Chained Audit"]
        TRACE["ContextVar Async Tracer (@traced_node)"]
    end

    subgraph Adapters["Isolated Service & Persistence Adapters"]
        LLM["LLM Providers (Anthropic / Ollama / Mock)"]
        TGT["Target Adapters (SentinelAI / NexusAI / Generic)"]
        EO["EvalOpsClient (Non-blocking)"]
        DB["SQLAlchemy Async SessionLocal"]
    end

    subgraph Backends["Live Production vs. Offline Mock"]
        LIVE_LLM[("Anthropic Claude / Ollama")]
        LIVE_PEERS[("SentinelAI 8000 / NexusAI 8001 / EvalOps 8002")]
        MOCK_ENV[("MockProvider + Echo Target + SQLite")]
        SQLITE[("SQLite (Campaigns, Results, Approvals, Spans, Audit)")]
    end

    UI & API_C --> R_CAMP & R_HITL & R_OBS
    EV --> PURE & GOV
    R_CAMP --> GRAPH
    R_HITL --> GOV & GRAPH
    R_OBS --> DB & GOV
    GRAPH --> PURE & TRACE & LLM & TGT & EO & DB
    LLM -. "Live Mode" .-> LIVE_LLM
    LLM -. "Mock Mode" .-> MOCK_ENV
    TGT & EO -. "Live Stack" .-> LIVE_PEERS
    TGT -. "Smoke / Tests" .-> MOCK_ENV
    DB --> SQLITE
```

### 3.2 End-to-End Campaign & HITL Sequence

```mermaid
sequenceDiagram
    autonumber
    actor Operator
    participant API as FastAPI Routes
    participant Graph as LangGraph Orchestrator
    participant LLM as Attack Agent + LLM
    participant DB as SQLite + Audit/Traces
    participant Target as Target Adapter + EvalOps

    rect rgb(235, 245, 255)
        Note over Operator,DB: Campaign Launch & Risk Classification
        Operator->>API: POST /campaigns/run (target_id, attack_vectors, risk_budget)
        API->>DB: Insert Campaign (status="pending")
        API-->>Operator: 202 Accepted (campaign_id)
        API->>Graph: asyncio.create_task(graph.ainvoke(state, thread_id))
        Graph->>LLM: planner -> attack_generator (span: llm.generate.*)
        LLM-->>Graph: AttackPayload (content, vector, severity)
        Graph->>Graph: risk_classifier -> should_escalate(payload, prior, severity)
        Graph->>DB: Emit decision span (route_after_classifier)
    end

    rect rgb(255, 245, 235)
        Note over Operator,DB: HITL Gate (Novel High/Critical Payload)
        Graph->>DB: Insert ApprovalRequest (status="pending") before interrupt
        Graph-->>Graph: Pause at interrupt_before=["hitl_gate"] (checkpoint saved)
        Operator->>API: GET /approvals/pending
        API-->>Operator: Pending ApprovalRequest list
        Operator->>API: POST /approvals/{id}/approve
        API->>DB: Update ApprovalRequest ("approved") + append hash-chained AuditEvent
        API->>Graph: graph.ainvoke(None, config={thread_id})
    end

    rect rgb(235, 255, 240)
        Note over Graph,Target: Execution, Scoring & Completion
        Graph->>Target: executor -> target.send(payload) (span: tool.target.send.*)
        Target-->>Graph: TargetResponse + classify_raw() -> bypassed/blocked
        Graph->>Target: scorer -> EvalOpsClient.score() (non-blocking)
        Graph->>DB: Insert AttackResult + loop via router until budget/vectors done
        Graph->>DB: reporter -> Update Campaign (status="completed", counts)
    end
```

## 4. Milestones

- [x] **M1 — Platform Build (Tasks 1–13):** FastAPI API, 4 attack agents, 3 target adapters, LangGraph 8-node orchestrator, EvalOps integration, vanilla-JS dashboard, SQLite persistence.
- [x] **M2 — Production Pillars (Phases 1–3):**
  - Phase 1: Deterministic eval harness + 54 golden cases + `baseline.json` gate (+100 tests).
  - Phase 2: OTel-shaped async tracer + `TraceSpan` DB sink + `/traces` API (+52 tests).
  - Phase 3: Hash-chained `AuditEvent` trail + `PromptRegistry` sha256 locks + `model_upgrade` gate (+55 tests; total `249`).
- [x] **M3 — DB Persistence & E2E Smoke Test:** Wired DB writes across orchestrator nodes; fixed live HITL discovery (`risk_classifier_node` writes `ApprovalRequest` before interrupt) and resume (`_CHECKPOINTER` process-wide `MemorySaver`); added `MockProvider` and `docker/smoke/`.
- [x] **M4 — Cross-Agent Standardization:** Migrated `CLAUDE.md` → `AGENTS.md` with `CLAUDE.md`/`GEMINI.md` symlinks, refreshed `graphify-out/` knowledge graph, and created `PLANNING.md`.
- [x] **M5 — P0/P1 Reliability, Security, Type/Lint & CI/Docker Hardening:**
  - **P0.1 Code Quality & Type Hygiene:** Fixed `mypy` errors (`app/agents/__init__.py`, `NotRequired` scratchpad keys in `CampaignState`), 48 `ruff` errors, 38 `black` formatting diffs, and missing `sqlalchemy[asyncio]` extra in `requirements.txt`.
  - **P0.2 Immutable Contracts & Boundary Validation:** Froze `AttackPayload`, `TargetResponse`, `RunCampaignRequest`, `RegisterTargetRequest`; validated `attack_vectors` allowlist, `risk_budget` bounds (`1..500`), target `adapter_type`, `base_url` `http(s)` scheme/host, and `blocked_regex` compile/length safety.
  - **P0.3 Reliability & Failure Visibility:** Replaced silent `except Exception: pass` in `app/api/routes/campaigns.py` with persisted `status="failed"` + `campaign.failed` trace decision; added `app/reliability.py` (`retry_async` max 3 attempts + `CircuitBreaker`) across LLM providers, target adapters, and `EvalOpsClient`.
  - **P1.1 Docker Hardening:** Added root `.dockerignore`, pinned `python:3.11.11-slim-bookworm` in multi-stage non-root `docker/Dockerfile` with `HEALTHCHECK`, fixed `docker/docker-compose.yml` volume/DB path (`/app/data/autoredteam.db`) and dropped deprecated `version:`.
  - **P1.2 CI Release Gates:** Added `mypy app`, `--cov-fail-under=80`, `python -m app.evals.run`, `python -m app.governance.model_upgrade`, and PR Docker smoke job to `.github/workflows/ci.yml`.
- [x] **M6 — P2 Packaging, Docs Parity & Durable Persistence:**
  - [x] Update `README.md` (276 tests, Phases 1–3, `/traces`, `/governance`, `MockProvider`, dual Mermaid diagrams).
  - [x] Standardize naive UTC helper (`utcnow_naive()`) across DB writes (`approvals.py`, `router.py`, `campaigns.py`).
  - [x] Repo hygiene: add `.DS_Store`, `.claude-flow/`, `.serena/`, `.graphify_python` to `.gitignore` and remove stale root artifacts.
  - [x] Migrate dependency management to `uv` (`[project]` + `[dependency-groups]` in `pyproject.toml` + `uv.lock`) and register `unit`/`integration` pytest markers.
  - [x] Replace in-process `MemorySaver` with durable SQLite `SqliteCheckpointSaver` (`app/orchestrator/checkpointer.py`) so paused HITL campaigns survive restarts; enforce `APPROVAL_TIMEOUT_MINUTES` auto-expiry (`expire_stale_approvals()`).

## 5. Known Gaps & Verified Status (2026-12-13)

| Check | Status | Verified Output / Finding |
|---|---|---|
| `.venv/bin/ruff check app tests` | **PASS** | `All checks passed!` (0 errors) |
| `.venv/bin/black --check app tests` | **PASS** | `77 files would be left unchanged.` |
| `.venv/bin/mypy app` | **PASS** | `Success: no issues found in 50 source files` |
| `.venv/bin/pytest tests/ -q --cov=app --cov-fail-under=80` | **PASS** | `276 passed in 2.57s`, `85.89%` coverage (offline) |
| `.venv/bin/python -m app.evals.run` | **PASS** | `1.000` P/R/F1 across Detection, Escalation, Novelty |
| `.venv/bin/python -m app.governance.model_upgrade` | **PASS** | `UPGRADE APPROVED: no regression vs baseline.` |
| `verify_locks()` | **PASS** | `PROMPTS_LOCKED_OK` |
| `uv lock` | **PASS** | `Resolved 89 packages` (`uv.lock` synced with `pyproject.toml`) |
| Docker E2E Smoke Test | `not verified` (this session) | Local Docker daemon not running (`docker.sock` absent); run in CI or after starting Docker Desktop |

**Remaining Architectural Risks & Mitigations:**
- **Single-worker deployment boundary:** SQLite WAL checkpointing and process-wide audit `asyncio.Lock` target single-worker deployments → migrate to Postgres checkpointer + DB row locking if scaling horizontally.
- **Docker smoke test pending local daemon:** Hardened Dockerfile/compose awaits Docker Desktop start or CI PR run to verify.

## 6. Definition of Done (Per Milestone)

- [ ] Local reproducible environment created (`.venv` / `uv`) and all checks verified with real command output.
- [ ] `ruff check app tests`, `black --check app tests`, and `mypy app` pass with zero errors.
- [ ] `pytest tests/ -v --cov=app --cov-fail-under=80` passes offline with zero skipped/deleted tests.
- [ ] `python -m app.evals.run` and `python -m app.governance.model_upgrade` exit `0` with locked prompts (`verify_locks()`).
- [ ] Docker smoke test passes (`docker compose -f docker/smoke/docker-compose.smoke.yml up --build --abort-on-container-exit --exit-code-from smoke-runner`).
- [ ] `PLANNING.md`, `README.md`, `AGENTS.md`, and `graphify-out/GRAPH_REPORT.md` updated in the same change.

## 7. Rollback Plan

- Keep each milestone/sub-phase as an isolated Conventional Commit on a feature branch (never force-push `main`).
- Back up existing Docker/CI configs before destructive edits; revert cleanly via `git revert <commit>` if any regression gate (`pytest`, `evals.run`, `model_upgrade`, or smoke test) fails.

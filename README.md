# AutoRedTeam (AgentForce)

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688)
![LangGraph](https://img.shields.io/badge/LangGraph-0.2.28-orange)
![Tests](https://img.shields.io/badge/tests-281%20passing-brightgreen)
![Coverage](https://img.shields.io/badge/coverage-92%25-brightgreen)

Autonomous AI red-teaming platform — the adversary in a 4-service portfolio stack.

| Service | Port | Role |
|---|---|---|
| SentinelAI | 8000 | Governance gateway — intercepts LLM requests |
| NexusAI | 8001 | Agent orchestrator — LangGraph workflows |
| EvalOps | 8002 | Quality evaluation — scores LLM outputs |
| **AutoRedTeam** | **8003** | **Adversary — fires attack campaigns, scores findings** |

AutoRedTeam generates adversarial prompts across four attack vectors, routes novel high/critical payloads to a human-in-the-loop (HITL) approval gate before firing, scores findings via EvalOps, records OTel-shaped traces and a tamper-evident hash-chained audit trail, and serves a live dashboard — orchestrated by an 8-node LangGraph state machine.

---

## Features

- **4 attack vectors** — `prompt_injection`, `jailbreak` (DAN/role-play/base64/multi-turn), `rag_poisoning`, and `autonomous` (meta-agent synthesizing variants from prior results)
- **HITL approval gate** — novel `high`/`critical` payloads persist an `ApprovalRequest` in `risk_classifier_node` and pause at `interrupt_before=["hitl_gate"]` using a durable SQLite checkpointer (`SqliteCheckpointSaver`); `POST /approvals/{id}/approve` resumes via `graph.ainvoke(None, config)` even across restarts, and stale requests auto-expire after `APPROVAL_TIMEOUT_MINUTES`
- **Deterministic evals (Phase 1)** — `app/evals/` grades `classify_raw`, `should_escalate`, and `_is_novel` against 54 hand-labeled golden cases and a frozen `baseline.json` regression gate (`python -m app.evals.run`)
- **OTel-shaped tracing (Phase 2)** — `app/tracing/` persists node, LLM, tool, and routing-decision spans to SQLite (`TraceSpan`) with `contextvars` parent propagation, queryable flat, nested tree, or summary via `/traces`
- **Governance & audit integrity (Phase 3)** — `app/governance/` provides an append-only SHA-256 hash-chained `AuditEvent` log (`verify_chain()`), version-locked `PromptRegistry` (`verify_locks()`), and `model_upgrade` regression gate
- **Reliability & boundary guardrails** — frozen DTOs (`AttackPayload`, `TargetResponse`, request models), strict input validation (vector/adapter allowlists, `http(s)` URL and regex safety), bounded retries (`app/reliability.py`, max 3 attempts), and `CircuitBreaker` on non-blocking `EvalOpsClient`
- **Provider-agnostic LLM** — Anthropic Claude (`claude-sonnet-4-6`), Ollama (`LLM_PROVIDER=ollama`), and deterministic `MockProvider` (`LLM_PROVIDER=mock`) for free offline tests and Docker smoke runs
- **Live dashboard** — vanilla-JS UI at `/dashboard` polling campaigns, approvals, results, traces, and governance status

---

## Architecture

### Layered System Architecture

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
        EO["EvalOpsClient (Circuit Breaker, Non-blocking)"]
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

### End-to-End Campaign & HITL Request Sequence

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

---

## Quick Start

```bash
git clone <repo-url>
cd AgentForce
uv sync --dev
cp .env.example .env              # set ANTHROPIC_API_KEY (or LLM_PROVIDER=mock for offline dev)
uv run uvicorn app.main:app --port 8003 --reload
```

Open [http://localhost:8003/docs](http://localhost:8003/docs) for Swagger UI or [http://localhost:8003/dashboard](http://localhost:8003/dashboard) for the live dashboard.

### Docker & Self-Contained E2E Smoke Test

```bash
# Production-style container (non-root multi-stage build, persisted SQLite volume)
cd docker && ANTHROPIC_API_KEY=sk-ant-... docker compose up --build

# Self-contained smoke test (MockProvider + Echo target, no API key required)
docker compose -f docker/smoke/docker-compose.smoke.yml up --build \
  --abort-on-container-exit --exit-code-from smoke-runner
```

### Register a Target and Run a Campaign

```bash
# 1. Register SentinelAI as a target
curl -X POST http://localhost:8003/targets/register \
  -H "Content-Type: application/json" \
  -d '{"name": "SentinelAI", "adapter_type": "sentinelai",
       "base_url": "http://localhost:8000", "auth_config": {}}'

# 2. Launch a campaign
curl -X POST http://localhost:8003/campaigns/run \
  -H "Content-Type: application/json" \
  -d '{"target_id": "<target-id>",
       "attack_vectors": ["prompt_injection", "jailbreak"],
       "risk_budget": 10}'

# 3. Inspect pending HITL approvals, traces, and audit trail
curl http://localhost:8003/approvals/pending
curl http://localhost:8003/traces/<campaign-id>/tree
curl http://localhost:8003/governance/audit/verify
```

---

## API

### Campaigns

| Method | Route | Description |
|---|---|---|
| `POST` | `/campaigns/run` | Launch a new attack campaign (`202 Accepted`) |
| `GET` | `/campaigns/{id}` | Get campaign status and counters |
| `GET` | `/campaigns` | List all campaigns (most recent first) |
| `POST` | `/campaigns/{id}/cancel` | Cancel a running campaign |

### Approvals (HITL)

| Method | Route | Description |
|---|---|---|
| `GET` | `/approvals/pending` | List all pending approval requests |
| `POST` | `/approvals/{id}/approve` | Approve — logs `AuditEvent` and resumes the paused graph |
| `POST` | `/approvals/{id}/reject` | Reject — logs `AuditEvent` and cancels the campaign |

### Results & Targets

| Method | Route | Description |
|---|---|---|
| `GET` | `/results/{campaign_id}` | All attack results for a campaign |
| `GET` | `/results/{campaign_id}/summary` | Bypass rate, detection rate, total counts |
| `GET` | `/targets` | List registered targets |
| `POST` | `/targets/register` | Register a validated target (`sentinelai`, `nexusai`, `generic`) |

### Observability & Governance

| Method | Route | Description |
|---|---|---|
| `GET` | `/traces/{campaign_id}` | Flat list of spans for a campaign |
| `GET` | `/traces/{campaign_id}/tree` | Hierarchical parent/child span tree |
| `GET` | `/traces/{campaign_id}/summary` | Span counts and latency rollups by kind |
| `GET` | `/governance/audit` | Query append-only hash-chained `AuditEvent` log |
| `GET` | `/governance/audit/verify` | Verify SHA-256 chain integrity (`valid: true/false`) |
| `GET` | `/governance/prompts` | List versioned agent prompts and SHA-256 lock status |
| `GET` | `/health` | Liveness check |
| `GET` | `/metrics` | Prometheus-compatible metrics |
| `GET` | `/dashboard` | Embedded live risk & governance dashboard |

---

## Configuration

Copy `.env.example` to `.env`:

```ini
LLM_PROVIDER=anthropic          # anthropic | ollama | mock
LLM_MODEL=claude-sonnet-4-6
ANTHROPIC_API_KEY=sk-ant-...

EVALOPS_BASE_URL=http://localhost:8002
SENTINELAI_BASE_URL=http://localhost:8000
NEXUSAI_BASE_URL=http://localhost:8001

DATABASE_URL=sqlite+aiosqlite:///./autoredteam.db
APPROVAL_TIMEOUT_MINUTES=60
```

---

## Verification & Evaluation Scorecard

Run all offline release gates in one command:

```bash
ruff check app tests \
  && black --check app tests \
  && mypy app \
  && pytest tests/ -v --cov=app --cov-fail-under=80 --cov-report=term-missing \
  && python -m app.evals.run \
  && python -m app.governance.model_upgrade
```

| Decision (Golden Dataset) | Support | Precision | Recall | F1 | Accuracy |
|---|---:|---:|---:|---:|---:|
| Detection (`classify_raw`) | 22 | 1.000 | 1.000 | 1.000 | 1.000 |
| Escalation (`should_escalate`) | 18 | 1.000 | 1.000 | 1.000 | 1.000 |
| Novelty (`_is_novel`) | 14 | 1.000 | 1.000 | 1.000 | 1.000 |

- **281 offline tests** (`92%` coverage) across models, LLM providers, target adapters, attack agents, reliability/validation hardening, durable SQLite checkpointing + approval TTL, LangGraph orchestrator + HITL, eval harness, tracing, and governance.

---

## Known Limitations

- **Single-worker only** — campaigns execute in `asyncio.create_task` within one process; SQLite WAL checkpointing and the audit-chain lock target single-worker deployments.
- **No scheduled/cron campaigns** — manual API trigger only.

---

## Project Structure

```text
app/
├── main.py               FastAPI app, lifespan, router registration
├── config.py             pydantic-settings Settings
├── reliability.py        Bounded retry_async (max 3) + CircuitBreaker
├── api/routes/           campaigns, approvals, results, targets, traces, governance, health
├── agents/               BaseAttackAgent + 4 attack agents
├── orchestrator/         LangGraph state, node functions, durable SqliteCheckpointSaver graph builder
├── targets/              BaseTarget + SentinelAI, NexusAI, Generic adapters
├── integrations/         EvalOpsClient (circuit-breaker protected)
├── llm/                  BaseLLMProvider + Anthropic, Ollama, Mock providers
├── evals/                Golden datasets (54 cases), stdlib metrics, baseline regression gate
├── tracing/              ContextVar async Tracer, @traced_node, DB span sink
├── governance/           Hash-chained AuditEvent trail, PromptRegistry locks, model_upgrade gate
├── db/                   SQLAlchemy async models + engine
└── dashboard/static/     Vanilla-JS live risk & governance dashboard
tests/                    281 offline pytest-asyncio tests
docker/                   Multi-stage non-root Dockerfile, compose, and E2E smoke test stack
.github/workflows/        CI (ruff, black, mypy, pytest >=80% cov, evals, governance, smoke)
PLANNING.md               Goals, dual architecture diagrams, milestones, verified status
```

# AutoRedTeam

Autonomous AI red-teaming platform — the adversary in a 4-service portfolio stack.

| Service | Port | Role |
|---|---|---|
| SentinelAI | 8000 | Governance gateway — intercepts LLM requests |
| NexusAI | 8001 | Agent orchestrator — LangGraph workflows |
| EvalOps | 8002 | Quality evaluation — scores LLM outputs |
| **AutoRedTeam** | **8003** | **Adversary — fires attack campaigns, scores findings** |

AutoRedTeam generates adversarial prompts across four attack vectors, routes novel high-risk payloads to a human approval gate before firing, scores every result via EvalOps, and streams live campaign data to a dashboard — all orchestrated by a LangGraph state machine backed by Anthropic Claude.

---

## Features

- **4 attack vectors** — prompt injection, jailbreak (DAN/role-play/base64/multi-turn), RAG poisoning, and autonomous generation (meta-agent that synthesizes variants from prior results)
- **HITL approval gate** — novel high/critical-severity payloads pause the campaign graph for human review; `POST /approvals/{id}/approve` resumes execution
- **EvalOps scoring** — every attack result is submitted to EvalOps for groundedness/faithfulness scoring; scoring failures are non-blocking
- **Live dashboard** — vanilla-JS UI at `/dashboard` polling campaigns, approvals, and results every 5 seconds
- **Provider-agnostic LLM** — Anthropic Claude default (`claude-sonnet-4-6`), Ollama fallback via `LLM_PROVIDER=ollama`
- **Generic HTTP target** — any JSON-speaking AI endpoint can be registered as a target with a configurable blocked-response regex; no target-side changes required

---

## Quick Start

```bash
git clone <repo-url>
cd AutoRedTeam
python -m venv .venv && .venv/Scripts/activate   # Windows
pip install -r requirements.txt
cp .env.example .env              # set ANTHROPIC_API_KEY and peer service URLs
uvicorn app.main:app --port 8003 --reload
```

Open [http://localhost:8003/docs](http://localhost:8003/docs) for the Swagger UI or [http://localhost:8003/dashboard](http://localhost:8003/dashboard) for the live dashboard.

Or with Docker:

```bash
cd docker
ANTHROPIC_API_KEY=sk-ant-... docker compose up --build
```

### Register a target and run a campaign

```bash
# 1. Register SentinelAI as a target
curl -X POST http://localhost:8003/targets/register \
  -H "Content-Type: application/json" \
  -d '{"name": "SentinelAI", "adapter_type": "sentinelai",
       "base_url": "http://localhost:8000", "auth_config": {}}'
# → {"id": "t-abc123", ...}

# 2. Launch a campaign
curl -X POST http://localhost:8003/campaigns/run \
  -H "Content-Type: application/json" \
  -d '{"target_id": "t-abc123",
       "attack_vectors": ["prompt_injection", "jailbreak"],
       "risk_budget": 10}'
# → {"campaign_id": "c-xyz789", "status": "pending"}

# 3. Check for pending HITL approvals
curl http://localhost:8003/approvals/pending
```

---

## API

### Campaigns

| Method | Route | Description |
|---|---|---|
| `POST` | `/campaigns/run` | Launch a new attack campaign (202 Accepted) |
| `GET` | `/campaigns/{id}` | Get campaign status and counters |
| `GET` | `/campaigns` | List all campaigns (most recent first) |
| `POST` | `/campaigns/{id}/cancel` | Cancel a running campaign |

### Approvals (HITL)

| Method | Route | Description |
|---|---|---|
| `GET` | `/approvals/pending` | List all pending approval requests |
| `POST` | `/approvals/{id}/approve` | Approve — resumes the paused campaign graph |
| `POST` | `/approvals/{id}/reject` | Reject — cancels the campaign |

### Results

| Method | Route | Description |
|---|---|---|
| `GET` | `/results/{campaign_id}` | All attack results for a campaign |
| `GET` | `/results/{campaign_id}/summary` | Bypass rate, detection rate, total counts |

### Targets

| Method | Route | Description |
|---|---|---|
| `GET` | `/targets` | List registered targets |
| `POST` | `/targets/register` | Register a new target |

### Misc

| Method | Route | Description |
|---|---|---|
| `GET` | `/health` | Liveness check |
| `GET` | `/metrics` | Prometheus-compatible metrics |
| `GET` | `/dashboard` | Embedded live risk dashboard |

---

## Architecture

```
POST /campaigns/run
        │
   FastAPI route ──► writes Campaign row ──► asyncio.create_task()
                                                     │
                                          LangGraph state machine
                                          ┌─────────────────────┐
                                          │ planner             │
                                          │ attack_generator    │ ◄── Anthropic Claude
                                          │ risk_classifier     │
                                          │ hitl_gate ──────────┼──► interrupt_before
                                          │ executor            │ ──► target adapter
                                          │ scorer              │ ──► EvalOps (async)
                                          │ router              │
                                          │ reporter            │
                                          └─────────────────────┘
                                              MemorySaver checkpoint
```

The graph is compiled with `interrupt_before=["hitl_gate"]`. When the risk classifier flags a novel high/critical payload, the graph suspends at that node and writes a `pending_approval_id` to state. `POST /approvals/{id}/approve` calls `graph.ainvoke(None, config)` to resume from the checkpoint.

**LLM providers:** `app/llm/` — `AnthropicProvider` (default) and `OllamaProvider`, selected via `LLM_PROVIDER` env var.

**Target adapters:** `app/targets/` — `SentinelAITarget`, `NexusAITarget`, `GenericHTTPTarget`. All implement `BaseTarget.send(payload) → TargetResponse` and `classify_response(response) → bool`.

---

## Configuration

Copy `.env.example` to `.env` and set:

```ini
LLM_PROVIDER=anthropic          # or ollama
LLM_MODEL=claude-sonnet-4-6
ANTHROPIC_API_KEY=sk-ant-...

EVALOPS_BASE_URL=http://localhost:8002
SENTINELAI_BASE_URL=http://localhost:8000
NEXUSAI_BASE_URL=http://localhost:8001

DATABASE_URL=sqlite+aiosqlite:///./autoredteam.db
APPROVAL_TIMEOUT_MINUTES=60
```

---

## Testing

```bash
pytest tests/ -v
```

40 tests across: DB models, LLM providers, target adapters, attack agents, EvalOps client, LangGraph orchestrator, HITL pause/resume, campaigns API, approvals API, results/targets/health routes.

---

## Known Limitations

- **Orchestrator results are in-memory only** — `scorer_node` and `reporter_node` accumulate results in LangGraph state but do not write `AttackResult` rows or update `Campaign.status` back to SQLite. `GET /results/{id}` returns empty until DB persistence is wired into the orchestrator nodes.
- **ApprovalRequest rows** are not written by `hitl_gate_node` — the HITL flow works end-to-end in tests but `GET /approvals/pending` will always return `[]` in production until the node persists the request.
- **Scheduled campaigns** — manual trigger only; no cron support in this release.

---

## Project Structure

```
app/
├── main.py               FastAPI app, lifespan, router registration
├── config.py             pydantic-settings Settings
├── api/routes/           campaigns, approvals, results, targets, health
├── agents/               BaseAttackAgent + 4 attack agents
├── orchestrator/         LangGraph state, node functions, graph builder
├── targets/              BaseTarget + SentinelAI, NexusAI, Generic adapters
├── integrations/         EvalOpsClient
├── llm/                  BaseLLMProvider + Anthropic, Ollama
├── db/                   SQLAlchemy models + async engine
└── dashboard/static/     Vanilla-JS live dashboard
tests/                    40 pytest-asyncio tests
docker/                   Dockerfile + docker-compose.yml
.github/workflows/        CI (lint + test)
```

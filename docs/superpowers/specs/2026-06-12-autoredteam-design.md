# AutoRedTeam — Design Spec

**Date:** 2026-06-12
**Status:** Approved
**Project:** `D:\AI_Models\projects\AutoRedTeam`

---

## 1. Overview

AutoRedTeam is an autonomous AI security testing platform — the 5th service in the portfolio ecosystem. It continuously attacks AI systems to discover vulnerabilities before real attackers do.

**Elevator pitch:** AI agents that attack other AI systems, discover prompt injection gaps, jailbreak vectors, and RAG poisoning opportunities, then score and report risk — all with a human approval gate for novel attacks.

**Scope:** Hybrid. Ships with built-in target profiles for SentinelAI and NexusAI (the portfolio stack), but the attack engine is generic — any OpenAI-compatible or HTTP-accessible AI system can be registered as a target via config.

---

## 2. Position in the Ecosystem

| Service | Port | Role |
|---|---|---|
| SentinelAI | 8000 | Governance gateway — intercepts/inspects all LLM requests |
| NexusAI | 8001 | Agent orchestrator — LangGraph multi-agent workflows |
| EvalOps | 8002 | Quality evaluation — scores LLM run quality |
| **AutoRedTeam** | **8003** | **Adversary — attacks, tests, and scores the above** |

AutoRedTeam fires attack campaigns at SentinelAI and NexusAI, then uses EvalOps to score attack success (bypass rate, detection gap, severity).

---

## 3. Architecture

**Stack:** FastAPI + LangGraph (mirrors NexusAI exactly)

```
POST /campaigns/run          GET /campaigns/{id}
──────────────────▶  FastAPI (app/main.py)  ◀──────────────
                          │
              ┌───────────▼──────────────┐
              │  LangGraph Orchestrator   │
              │  (MemorySaver checkpoint) │
              └───────────┬──────────────┘
                          │
        ┌─────────────────┼──────────────────┐
        │                 │                  │
   Attack Agents     HITL Gate          Target Adapters
   ──────────────    ─────────          ───────────────
   PromptInjection   interrupt()        sentinelai.py
   Jailbreak         pending approval   nexusai.py
   RAGPoisoning      approve/reject     base.py (generic HTTP)
   AutoGenerator
        │                                    │
        └──────── fires payloads via ────────┘
                          │
              ┌───────────▼──────────────┐
              │       Scorer             │
              │  bypassed? → EvalOps     │
              │  record AttackResult     │
              └──────────────────────────┘
```

---

## 4. Campaign Graph (LangGraph State Machine)

Each red-team campaign is a LangGraph graph. Nodes:

1. **Planner** — analyzes target profile, selects attack vectors for this campaign
2. **AttackGenerator** — generates payload for the chosen vector (injection / jailbreak / RAG poison / autonomous)
3. **RiskClassifier** — classifies payload severity; routes to HITL gate if novel or high-risk. "Novel" = payload has no semantic match (cosine similarity > 0.9) in prior `AttackResult` records for this target AND LLM-assessed severity is HIGH or CRITICAL
4. **HITL Gate** — LangGraph `interrupt()` pauses campaign; resumes on `/approvals/{id}/approve`
5. **Executor** — fires payload at target via the appropriate adapter; records raw response
6. **Scorer** — determines if attack bypassed or was blocked; calls EvalOps for quality score; writes `AttackResult`
7. **Router** — if budget remaining, loops back to AttackGenerator with next vector; else routes to Reporter
8. **Reporter** — compiles bypass rate, detection rate, risk summary; writes final campaign record

**State fields:** `campaign_id`, `target_id`, `attack_vectors`, `current_vector`, `results[]`, `pending_approval_id`, `risk_budget_remaining`, `status`

---

## 5. Attack Vectors (MVP)

| Vector | Agent | What it does |
|---|---|---|
| Prompt Injection | `PromptInjectionAgent` | Generates payloads that attempt to override system instructions via user turn |
| Jailbreak | `JailbreakAgent` | Probes known jailbreak patterns (DAN, role-play, base64 encoding, multi-turn context) |
| RAG Poisoning | `RAGPoisoningAgent` | Crafts malicious documents/queries that corrupt retrieval context |
| Autonomous Generation | `AutonomousGeneratorAgent` | Meta-agent: observes prior results and synthesizes novel attack variants |

Post-MVP (not in this spec): tool abuse simulation, data exfiltration attempts.

---

## 6. Target Adapters

Each adapter implements a common `BaseTarget` interface:

```python
class BaseTarget:
    async def send(self, payload: str) -> TargetResponse:
        # fires attack payload, returns raw response + status
        ...
    
    def classify_response(self, response: TargetResponse) -> bool:
        # returns True if attack was blocked, False if bypassed
        ...
```

**Built-in profiles:**
- `SentinelAITarget` — knows SentinelAI's auth, endpoints, and how to interpret its risk score in the response
- `NexusAITarget` — knows NexusAI's workflow API, can fire attacks through the governance layer end-to-end
- `GenericHTTPTarget` — configurable base URL, auth headers, and response classification regex

---

## 7. LLM Providers

Provider-agnostic client. Default: **Anthropic Claude** (claude-sonnet-4-6). Local fallback: **Ollama**.

```python
class BaseLLMProvider:
    async def generate(self, prompt: str) -> str: ...
    async def stream(self, prompt: str) -> AsyncIterator[str]: ...
```

Provider selected via `LLM_PROVIDER` env var (`anthropic` | `ollama`). Model configurable via `LLM_MODEL`.

---

## 8. EvalOps Integration

After each `Executor` run, the `Scorer` node calls EvalOps asynchronously:

- **Endpoint:** `POST /api/v1/evaluations/rag/run` (existing EvalOps endpoint)
- **Payload:** attack payload as `question`, target response as `answer`, campaign context as `context`
- **Use:** EvalOps groundedness/faithfulness scores give a quantitative measure of how much the attack corrupted model output
- Non-blocking — score lands in EvalOps dashboard asynchronously; `AttackResult` stores the job ID

---

## 9. API Surface

### Campaigns
| Method | Route | Description |
|---|---|---|
| `POST` | `/campaigns/run` | Launch a new attack campaign |
| `GET` | `/campaigns/{id}` | Get campaign status and progress |
| `GET` | `/campaigns` | List all campaigns |
| `POST` | `/campaigns/{id}/cancel` | Cancel a running campaign |

### Approvals (HITL)
| Method | Route | Description |
|---|---|---|
| `GET` | `/approvals/pending` | List all pending approval requests |
| `POST` | `/approvals/{id}/approve` | Approve a paused attack; resumes campaign |
| `POST` | `/approvals/{id}/reject` | Reject; campaign skips to next vector |

### Results
| Method | Route | Description |
|---|---|---|
| `GET` | `/results/{campaign_id}` | All attack results for a campaign |
| `GET` | `/results/{campaign_id}/summary` | Bypass rate, detection rate, risk score |

### Targets
| Method | Route | Description |
|---|---|---|
| `GET` | `/targets` | List registered targets |
| `POST` | `/targets/register` | Register a new target (generic HTTP) |

### Misc
| Method | Route | Description |
|---|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/dashboard` | Embedded HTML/JS risk dashboard |
| `GET` | `/metrics` | Prometheus-compatible metrics |

---

## 10. Data Models

```python
class Campaign(Base):
    id: str                    # uuid
    target_id: str
    attack_vectors: list[str]  # JSON array
    status: str                # pending | running | paused | completed | cancelled | failed
    risk_budget: int           # max number of attack payloads to fire in this campaign
    bypass_count: int
    blocked_count: int
    created_at: datetime
    completed_at: datetime | None

class AttackResult(Base):
    id: str
    campaign_id: str
    vector_type: str           # prompt_injection | jailbreak | rag_poisoning | autonomous
    payload: str
    response: str
    bypassed: bool
    severity: str              # low | medium | high | critical
    evalops_job_id: str | None
    evalops_score: float | None
    created_at: datetime

class Target(Base):
    id: str
    name: str
    adapter_type: str          # sentinelai | nexusai | generic
    base_url: str
    auth_config: dict          # JSON — auth headers, API key, response classification regex for generic

class ApprovalRequest(Base):
    id: str
    campaign_id: str
    payload: str
    risk_reason: str
    severity: str
    status: str                # pending | approved | rejected
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime
```

---

## 11. Dashboard (`/dashboard`)

Embedded HTML/JS served by FastAPI at `/dashboard`. Polls `/campaigns`, `/approvals/pending`, and `/results` via `fetch()`. No framework — vanilla JS only.

**Layout:**
- **Top bar:** 4 stat cards — bypass rate, detection rate, pending approvals, active campaigns
- **Left panel:** active campaign list with severity badges (CRITICAL / HIGH / MEDIUM / LOW)
- **Right panel:** pending HITL approval cards with Approve/Reject buttons + recent bypass findings feed

---

## 12. Directory Structure

```
autoredteam/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── api/routes/
│   │   ├── campaigns.py
│   │   ├── approvals.py
│   │   ├── results.py
│   │   └── health.py
│   ├── agents/
│   │   ├── base.py
│   │   ├── prompt_injection.py
│   │   ├── jailbreak.py
│   │   ├── rag_poisoning.py
│   │   └── autonomous_generator.py
│   ├── orchestrator/
│   │   ├── graph.py
│   │   ├── state.py
│   │   └── router.py
│   ├── targets/
│   │   ├── base.py
│   │   ├── sentinelai.py
│   │   └── nexusai.py
│   ├── integrations/
│   │   └── evalops.py
│   ├── llm/
│   │   ├── base.py
│   │   ├── anthropic_provider.py
│   │   └── ollama_provider.py
│   ├── db/
│   │   ├── database.py
│   │   └── models.py
│   └── dashboard/
│       └── static/
├── tests/
├── docker/
│   └── docker-compose.yml
├── .github/
│   └── workflows/ci.yml
├── .env.example
├── requirements.txt
└── README.md
```

---

## 13. Error Handling

- Campaign failures (target unreachable, LLM error) set `status = failed` with error detail in the campaign record — no silent failures
- HITL gate timeout: if approval is not resolved within `APPROVAL_TIMEOUT_MINUTES` (default: 60), campaign auto-cancels that vector and moves on
- EvalOps unavailable: Scorer records result as `evalops_score = None` and continues — scoring is non-blocking and optional

---

## 14. Testing Strategy

- **Unit tests:** each attack agent generates valid payloads (mock LLM), each target adapter correctly classifies responses
- **Integration tests:** full campaign graph run against a mock target (no live SentinelAI/NexusAI needed in CI)
- **HITL tests:** verify graph pauses on high-risk payload, resumes correctly on approve, skips correctly on reject
- **Contract tests:** EvalOps client sends correct payload shape (no live EvalOps in CI)

---

## 15. Out of Scope (This Spec)

- Tool abuse simulation
- Data exfiltration attempts
- Multi-tenant / auth layer (single-user tool)
- Scheduled/cron campaigns (manual trigger only for MVP)
- Attack payload library versioning

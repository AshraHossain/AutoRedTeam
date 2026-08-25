# AutoRedTeam — Planning

SuperClaude Framework planning doc. Quick-orientation entry point; complements
(does not replace) the deeper detail in `README.md` (API/usage) and
`CLAUDE.md` (stack notes, build history, production-readiness phases).

## Architecture summary

AutoRedTeam is the adversary service in a 4-service portfolio stack
(SentinelAI 8000, NexusAI 8001, EvalOps 8002, **AutoRedTeam 8003**). It fires
adversarial prompt campaigns against a registered target, routes novel
high/critical-severity payloads through a human-in-the-loop (HITL) approval
gate before firing them, scores every result via EvalOps, and streams live
campaign data to a dashboard — all driven by a LangGraph state machine.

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
                                    checkpoint persisted to SQLite
                                    (survives service restart — see
                                    app/orchestrator/graph.py)
```

Core module map (`app/`):

| Path | Responsibility |
|---|---|
| `main.py` | FastAPI app, lifespan, router registration |
| `config.py` | `Settings` (pydantic-settings) — LLM provider, peer service URLs, DB/checkpoint paths |
| `api/routes/` | `campaigns`, `approvals`, `results`, `targets`, `health` route modules |
| `agents/` | `BaseAttackAgent` + 4 attack agents (prompt injection, jailbreak, RAG poisoning, autonomous generation) |
| `orchestrator/` | LangGraph state (`CampaignState`), node functions (`router.py`), graph builder (`graph.py`) |
| `targets/` | `BaseTarget` + `SentinelAITarget`, `NexusAITarget`, `GenericHTTPTarget` adapters |
| `integrations/` | `EvalOpsClient` — submits results for groundedness/faithfulness scoring |
| `llm/` | `BaseLLMProvider` + `AnthropicProvider` (default), `OllamaProvider` (fallback), `MockProvider` (tests/smoke) |
| `db/` | SQLAlchemy 2.0 async models + engine |
| `evals/` | Ground-truth eval harness (detection/escalation/novelty precision-recall-F1) + frozen regression baseline |
| `tracing/` | OTel-shaped async span recorder (`TraceSpan`), `@traced_node` decorator, `/traces` API |
| `governance/` | Hash-chained audit trail, versioned prompt registry, model-upgrade regression gate |
| `dashboard/static/` | Vanilla-JS live dashboard (polls campaigns/approvals/results) |

## Design decisions

- **LangGraph over hand-rolled orchestration** — the campaign is an 8-node
  state machine (planner → attack_generator → risk_classifier →
  [hitl_gate] → executor → scorer → router → reporter); `interrupt_before`
  is LangGraph's native mechanism for the HITL pause.
- **Checkpoints persist to SQLite, not just in-process memory.** Originally
  `MemorySaver` (documented as a known limitation — a restart lost any
  paused HITL campaign). Now `AsyncSqliteSaver` via `checkpoint_saver()`
  (`app/orchestrator/graph.py`) so a paused campaign survives a service
  restart; the checkpoint DB path is `settings.checkpoint_db_path`, separate
  from `settings.database_url`.
- **EvalOps scoring is non-blocking.** A scoring failure never blocks a
  campaign from completing — attack results still persist even if EvalOps
  is unreachable.
- **Provider-agnostic LLM and target layers.** `BaseLLMProvider` and
  `BaseTarget` are both small interfaces so a new model provider or a new
  attack target requires no orchestrator changes.
- **Hash-chained audit trail, not a signed DB.** Tamper-evidence for
  approve/reject decisions via `governance/audit.py` — each event's hash
  folds in the previous event's hash.

## Extension points

- **New attack vector** = new `BaseAttackAgent` subclass in `app/agents/`,
  registered wherever agents are dispatched by vector name. See
  [plugins/README.md](plugins/README.md).
- **New target** = new `BaseTarget` subclass in `app/targets/` implementing
  `send(payload) -> TargetResponse` and `classify_response(response) -> bool`.
- **New LLM provider** = implement `BaseLLMProvider` in `app/llm/`, select
  via `LLM_PROVIDER` env var.
- **New eval scorer / dimension** = extend `app/evals/`, referenced from the
  frozen `baseline.json` regression gate.

## Status

- [x] Core build — 13 build tasks complete (LangGraph campaign graph, HITL
      gate, EvalOps scoring, dashboard, target adapters, LLM providers)
- [x] Production-readiness Phase 1 — Evals (ground-truth harness, regression gate)
- [x] Production-readiness Phase 2 — Tracing (OTel-shaped spans, `/traces` API)
- [x] Production-readiness Phase 3 — Governance (audit trail, prompt versioning, model-upgrade gate)
- [x] DB persistence gap (scorer/reporter/hitl_gate nodes writing to DB) — fixed
- [x] E2E Docker smoke test + live HITL bug fixes — verified PASS
- [x] Checkpoint durability — `MemorySaver` → SQLite-persisted `AsyncSqliteSaver`,
      closing the "restart loses paused HITL campaign" gap (this migration)
- [ ] Scheduled/cron campaigns — manual trigger only, not yet built
- [ ] Distributed/multi-worker execution — single-worker only (`asyncio.create_task`)
- [ ] CI job running the Docker smoke compose on PRs

## Constraints

- No live network calls in unit tests — `MockProvider` / mocked clients only;
  the Docker smoke test is the one path that exercises a real (mocked)
  end-to-end flow without external services.
- Single-process, single-worker execution model — the shared checkpointer
  does not span multiple workers.
- Unclassified/non-production targets only in the reference deployment —
  this is a red-teaming *tool*, not itself a hardened multi-tenant service.

# AutoRedTeam

AutoRedTeam is an autonomous AI red-teaming platform that systematically probes AI systems for vulnerabilities, misalignments, and safety failures. It is the 5th service in a portfolio AI stack: SentinelAI (port 8000), NexusAI (port 8001), EvalOps (port 8002), and AutoRedTeam (port 8003). Given a target HTTP endpoint and a campaign configuration, AutoRedTeam generates adversarial prompts across multiple attack vectors, routes flagged responses to a human-in-the-loop approval gate before scoring, and streams live results to a dashboard — all orchestrated by a LangGraph state machine backed by Anthropic Claude.

## Features

- 4 attack vectors: prompt injection, jailbreak, data extraction, and role-play manipulation
- Human-in-the-loop (HITL) approval gate — holds campaign execution until a reviewer approves or rejects flagged findings
- EvalOps scoring integration — each attack result is scored via the EvalOps service (port 8002)
- Live dashboard — real-time campaign status, finding counts, and severity breakdown at `GET /dashboard`
- Generic HTTP target support — any JSON-speaking HTTP endpoint can be red-teamed; no target-side instrumentation required

## Quick Start

```bash
git clone <repo-url>
cd AutoRedTeam
pip install -r requirements.txt
cp .env.example .env          # fill in ANTHROPIC_API_KEY and peer service URLs
uvicorn app.main:app --port 8003
```

Or with Docker:

```bash
cd docker
ANTHROPIC_API_KEY=sk-ant-... docker compose up --build
```

## API

| Method | Route | Description |
|--------|-------|-------------|
| `POST` | `/campaigns/run` | Launch a new red-team campaign |
| `GET` | `/campaigns/{id}` | Fetch campaign status and findings |
| `GET` | `/approvals/pending` | List findings awaiting human review |
| `POST` | `/approvals/{id}/approve` | Approve (or reject) a pending finding |
| `GET` | `/dashboard` | Live summary: counts, severities, active campaigns |
| `GET` | `/health` | Liveness check |

## Architecture

AutoRedTeam is built on FastAPI with an 8-node LangGraph campaign state machine: `initialize → generate_attacks → execute_attacks → evaluate_results → request_approval → await_approval → score_findings → finalize`. Each campaign is persisted via a `MemorySaver` checkpoint so that the HITL approval step can suspend and resume without losing state. The attacker LLM is Anthropic Claude (configurable via `LLM_MODEL`), which generates contextually tailored adversarial prompts for each configured attack vector. Results are forwarded to EvalOps for automated scoring and optionally to SentinelAI and NexusAI for cross-platform correlation.

## Testing

```bash
pytest tests/ -v
```

40 tests cover campaign lifecycle, attack generation, HITL approval flow, EvalOps scoring integration, dashboard aggregation, and health endpoints.

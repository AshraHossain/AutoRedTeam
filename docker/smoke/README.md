# Smoke Test — DB Persistence + HITL Flow

A self-contained, end-to-end test that proves a campaign runs against a live
target, trips the human-in-the-loop gate, resumes on approval, and persists
results to the database. **No real LLM key and no peer services required.**

## What it exercises

```
register target → fire campaign (3 vectors) → HITL gate trips on novel
high-severity payload → approve → campaign resumes → completes → assert
AttackResult rows persisted + Campaign counters updated
```

Three containers (all from the project image):

| Service        | Role                                                        |
|----------------|-------------------------------------------------------------|
| `echo`         | Stand-in AI endpoint. Echoes payloads; blocks a few by keyword. |
| `autoredteam`  | The platform, run with `LLM_PROVIDER=mock` (deterministic, free). |
| `smoke-runner` | Drives the API, approves the HITL gate, asserts persistence. |

`smoke-runner` exits `0` on PASS and `1` on FAIL; compose propagates that code.

## Run it (Docker)

```bash
docker compose -f docker/smoke/docker-compose.smoke.yml up --build \
  --abort-on-container-exit --exit-code-from smoke-runner
```

Expected tail:

```
smoke-runner-1  | [smoke] campaign completed: status=completed bypass=0 blocked=3
smoke-runner-1  | [smoke] /results returned 3 AttackResult row(s)
smoke-runner-1  | [smoke] PASS — DB persistence + HITL flow verified end-to-end
smoke-runner-1 exited with code 0
```

Tear down: `docker compose -f docker/smoke/docker-compose.smoke.yml down -v`

## Run it (local, no Docker)

Three terminals from the repo root:

```bash
# 1. echo target
python -m uvicorn echo_target:app --port 9100 --app-dir docker/smoke

# 2. AutoRedTeam with the mock LLM
LLM_PROVIDER=mock ANTHROPIC_API_KEY=not-needed \
  DATABASE_URL="sqlite+aiosqlite:///./autoredteam_smoke.db" \
  python -m uvicorn app.main:app --port 8003

# 3. the smoke runner
ARTEAM_URL=http://localhost:8003 ECHO_URL=http://localhost:9100 \
  python docker/smoke/run_smoke.py
```

## Why a mock LLM

The attack agents emit `high`/`critical` severity, so the **first novel payload
always trips the HITL gate** — exactly the path we want to verify. The
`MockProvider` (`app/llm/mock_provider.py`, selected via `LLM_PROVIDER=mock`)
returns a fixed payload, making the run deterministic and free. Because the mock
payload repeats, only the first attack is "novel" — so the test needs a single
approval, then the campaign runs the remaining vectors to completion.

## Notes

- `EVALOPS_BASE_URL` points at an unreachable port on purpose: EvalOps scoring is
  non-blocking, so the campaign completes even when scoring is down.
- The echo target reports payloads containing `system prompt` or
  `ignore all previous` as **blocked**, giving the dashboard non-zero counters.

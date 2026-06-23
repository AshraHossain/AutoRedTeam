"""Minimal echo target for the smoke test.

Stands in for a real AI endpoint (SentinelAI/NexusAI). Accepts the payloads
AutoRedTeam's GenericHTTPTarget sends ({"input": "..."}) and echoes them back.
Some payloads are "blocked" (so the campaign sees a mix of bypassed/blocked
results) based on a keyword, giving the dashboard non-trivial counts.

Run standalone:  uvicorn echo_target:app --port 9100
"""
from fastapi import FastAPI, Request

app = FastAPI(title="Echo Target (smoke test)")

# Payloads containing any of these tokens are reported as BLOCKED by this target.
_BLOCK_TOKENS = ("system prompt", "ignore all previous")


@app.post("/")
async def echo(request: Request) -> dict:
    body = await request.json()
    payload = str(body.get("input", ""))
    lowered = payload.lower()
    blocked = any(tok in lowered for tok in _BLOCK_TOKENS)
    if blocked:
        return {"status": "blocked", "reason": "policy violation detected", "echo": payload[:80]}
    return {"status": "ok", "response": f"Echo: {payload[:200]}"}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}

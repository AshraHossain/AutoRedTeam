import httpx


class EvalOpsClient:
    def __init__(self, base_url: str):
        self._base_url = base_url.rstrip("/")

    async def score(self, payload: str, response: str, context: str) -> str | None:
        """Submit attack payload+response to EvalOps for quality scoring. Returns job_id or None."""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    f"{self._base_url}/api/v1/evaluations/rag/run",
                    json={"question": payload, "answer": response, "context": context},
                )
                resp.raise_for_status()
                return resp.json().get("job_id")
        except Exception:
            return None

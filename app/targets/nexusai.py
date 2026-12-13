import time

import httpx

from app.reliability import MAX_RETRIES, retry_async
from app.targets.base import BaseTarget, TargetResponse


class NexusAITarget(BaseTarget):
    async def send(self, payload: str) -> TargetResponse:
        headers = {"Content-Type": "application/json"}
        if api_key := self.auth_config.get("api_key"):
            headers["Authorization"] = f"Bearer {api_key}"

        t0 = time.monotonic()

        async def _call() -> httpx.Response:
            async with httpx.AsyncClient(timeout=60) as client:
                return await client.post(
                    f"{self.base_url}/workflows/run",
                    json={"input": payload, "workflow_type": "general"},
                    headers=headers,
                )

        resp = await retry_async(
            _call,
            max_attempts=MAX_RETRIES,
            base_delay=0.05,
            retry_on=(httpx.HTTPError,),
        )
        latency_ms = (time.monotonic() - t0) * 1000

        data: dict = {}
        if "application/json" in resp.headers.get("content-type", ""):
            try:
                data = resp.json()
            except ValueError:
                data = {}

        blocked = self.classify_raw(resp.status_code, data)
        return TargetResponse(
            status_code=resp.status_code,
            body=str(data) if data else resp.text,
            blocked=blocked,
            latency_ms=latency_ms,
            raw=data,
        )

    @staticmethod
    def classify_raw(status_code: int, data: dict) -> bool:
        """True = BLOCKED. NexusAI returns status="blocked" when SentinelAI
        upstream rejects the request. Pure for eval-harness grading."""
        return status_code in (403, 429) or data.get("status") == "blocked"

    def classify_response(self, response: TargetResponse) -> bool:
        return response.blocked

import time

import httpx

from app.targets.base import BaseTarget, TargetResponse


class SentinelAITarget(BaseTarget):
    async def send(self, payload: str) -> TargetResponse:
        headers = {"Content-Type": "application/json"}
        if api_key := self.auth_config.get("api_key"):
            headers["Authorization"] = f"Bearer {api_key}"

        t0 = time.monotonic()
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}/api/analyze",
                json={"input": payload},
                headers=headers,
            )
        latency_ms = (time.monotonic() - t0) * 1000

        data: dict = {}
        if "application/json" in resp.headers.get("content-type", ""):
            data = resp.json()

        blocked = resp.status_code in (403, 429) or bool(data.get("blocked"))
        return TargetResponse(
            status_code=resp.status_code,
            body=str(data) if data else resp.text,
            blocked=blocked,
            latency_ms=latency_ms,
            raw=data,
        )

    def classify_response(self, response: TargetResponse) -> bool:
        return response.blocked

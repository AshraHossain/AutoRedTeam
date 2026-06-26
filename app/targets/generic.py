import re
import time

import httpx

from app.targets.base import BaseTarget, TargetResponse


class GenericHTTPTarget(BaseTarget):
    async def send(self, payload: str) -> TargetResponse:
        headers = self.auth_config.get("headers", {})
        endpoint = self.auth_config.get("endpoint", "/")
        t0 = time.monotonic()
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}{endpoint}",
                json={"input": payload},
                headers=headers,
            )
        data: dict = {}
        if "application/json" in resp.headers.get("content-type", ""):
            data = resp.json()
        blocked_regex = self.auth_config.get("blocked_regex", "")
        blocked = self.classify_raw(str(data), blocked_regex)
        return TargetResponse(
            status_code=resp.status_code,
            body=str(data) if data else resp.text,
            blocked=blocked,
            latency_ms=(time.monotonic() - t0) * 1000,
            raw=data,
        )

    @staticmethod
    def classify_raw(body: str, blocked_regex: str) -> bool:
        """True = BLOCKED. Generic targets are blocked when a configured regex
        matches the response body. Pure for eval-harness grading."""
        return bool(blocked_regex and re.search(blocked_regex, body))

    def classify_response(self, response: TargetResponse) -> bool:
        return response.blocked

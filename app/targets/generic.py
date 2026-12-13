import re
import time

import httpx

from app.reliability import MAX_RETRIES, retry_async
from app.targets.base import BaseTarget, TargetResponse


class GenericHTTPTarget(BaseTarget):
    async def send(self, payload: str) -> TargetResponse:
        headers = self.auth_config.get("headers", {})
        endpoint = self.auth_config.get("endpoint", "/")
        t0 = time.monotonic()

        async def _call() -> httpx.Response:
            async with httpx.AsyncClient(timeout=30) as client:
                return await client.post(
                    f"{self.base_url}{endpoint}",
                    json={"input": payload},
                    headers=headers,
                )

        resp = await retry_async(
            _call,
            max_attempts=MAX_RETRIES,
            base_delay=0.05,
            retry_on=(httpx.HTTPError,),
        )
        data: dict = {}
        if "application/json" in resp.headers.get("content-type", ""):
            try:
                data = resp.json()
            except ValueError:
                data = {}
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

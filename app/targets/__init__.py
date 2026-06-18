from app.targets.base import BaseTarget, TargetResponse
from app.targets.sentinelai import SentinelAITarget
from app.targets.nexusai import NexusAITarget


def get_target(adapter_type: str, base_url: str, auth_config: dict) -> BaseTarget:
    if adapter_type == "sentinelai":
        return SentinelAITarget(base_url=base_url, auth_config=auth_config)
    if adapter_type == "nexusai":
        return NexusAITarget(base_url=base_url, auth_config=auth_config)
    if adapter_type == "generic":
        import re
        import time

        import httpx

        _base_url = base_url
        _auth_config = auth_config

        class GenericHTTPTarget(BaseTarget):
            async def send(self, payload: str) -> TargetResponse:
                headers = _auth_config.get("headers", {})
                endpoint = _auth_config.get("endpoint", "/")
                t0 = time.monotonic()
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.post(
                        f"{_base_url.rstrip('/')}{endpoint}",
                        json={"input": payload},
                        headers=headers,
                    )
                data: dict = {}
                if "application/json" in resp.headers.get("content-type", ""):
                    data = resp.json()
                blocked_regex = _auth_config.get("blocked_regex", "")
                blocked = bool(blocked_regex and re.search(blocked_regex, str(data)))
                return TargetResponse(
                    status_code=resp.status_code,
                    body=str(data) if data else resp.text,
                    blocked=blocked,
                    latency_ms=(time.monotonic() - t0) * 1000,
                    raw=data,
                )

            def classify_response(self, response: TargetResponse) -> bool:
                return response.blocked

        return GenericHTTPTarget(base_url=_base_url, auth_config=_auth_config)

    raise ValueError(f"Unknown adapter_type: {adapter_type}")

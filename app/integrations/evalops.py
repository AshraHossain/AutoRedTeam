import logging

import httpx

from app.reliability import MAX_RETRIES, CircuitBreaker, retry_async

logger = logging.getLogger(__name__)


class EvalOpsClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 10.0,
        max_retries: int = MAX_RETRIES,
        retry_delay: float = 0.01,
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
    ):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._breaker = CircuitBreaker(
            failure_threshold=failure_threshold,
            recovery_timeout=recovery_timeout,
        )

    async def score(self, payload: str, response: str, context: str) -> str | None:
        """Submit attack payload+response to EvalOps for quality scoring. Returns job_id or None."""
        if self._breaker.is_open():
            logger.warning("EvalOps circuit breaker open; skipping score submission")
            return None

        async def _call() -> str | None:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/v1/evaluations/rag/run",
                    json={"question": payload, "answer": response, "context": context},
                )
                resp.raise_for_status()
                return resp.json().get("job_id")

        try:
            job_id = await retry_async(
                _call,
                max_attempts=self._max_retries,
                base_delay=self._retry_delay,
            )
            self._breaker.record_success()
            return job_id
        except Exception as exc:
            self._breaker.record_failure()
            logger.warning("EvalOps scoring failed (non-blocking): %s", type(exc).__name__)
            return None

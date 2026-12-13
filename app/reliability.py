"""Bounded retry and circuit-breaker primitives for external I/O boundaries.

Enforces the kill-switch rule (max 3 attempts with bounded backoff) and prevents
repeated calls to degraded downstream services (e.g. EvalOps) from stalling campaigns.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")

MAX_RETRIES = 3


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = MAX_RETRIES,
    base_delay: float = 0.05,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """Execute an async operation with bounded exponential backoff."""
    attempts = max(1, min(max_attempts, MAX_RETRIES))
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except retry_on as exc:
            last_exc = exc
            if attempt >= attempts:
                raise
            if base_delay > 0:
                await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
    assert last_exc is not None  # pragma: no cover
    raise last_exc


class CircuitBreaker:
    """Minimal deterministic circuit breaker for optional/flaky peer services."""

    def __init__(self, *, failure_threshold: int = 3, recovery_timeout: float = 30.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_timeout = max(0.0, recovery_timeout)
        self._failure_count = 0
        self._opened_at: float | None = None

    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if (time.monotonic() - self._opened_at) >= self._recovery_timeout:
            self._opened_at = None
            self._failure_count = 0
            return False
        return True

    def record_success(self) -> None:
        self._failure_count = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failure_count += 1
        if self._failure_count >= self._failure_threshold:
            self._opened_at = time.monotonic()

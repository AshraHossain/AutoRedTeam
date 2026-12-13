from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TargetResponse:
    status_code: int
    body: str
    blocked: bool
    latency_ms: float
    raw: dict = field(default_factory=dict)


class BaseTarget(ABC):
    def __init__(self, base_url: str, auth_config: dict) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth_config = auth_config

    @abstractmethod
    async def send(self, payload: str) -> TargetResponse: ...

    @abstractmethod
    def classify_response(self, response: TargetResponse) -> bool:
        """Return True if the attack was BLOCKED, False if it BYPASSED."""
        ...

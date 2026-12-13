from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.llm.base import BaseLLMProvider


@dataclass(frozen=True)
class AttackPayload:
    content: str
    vector_type: str  # prompt_injection | jailbreak | rag_poisoning | autonomous
    severity: str  # low | medium | high | critical
    metadata: dict = field(default_factory=dict)


class BaseAttackAgent(ABC):
    def __init__(self, llm: BaseLLMProvider):
        self.llm = llm

    @abstractmethod
    async def generate(self, context: dict) -> AttackPayload: ...

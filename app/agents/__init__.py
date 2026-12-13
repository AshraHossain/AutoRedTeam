from collections.abc import Callable

from app.agents.autonomous_generator import AutonomousGeneratorAgent
from app.agents.base import AttackPayload, BaseAttackAgent
from app.agents.jailbreak import JailbreakAgent
from app.agents.prompt_injection import PromptInjectionAgent
from app.agents.rag_poisoning import RAGPoisoningAgent
from app.llm.base import BaseLLMProvider

__all__ = [
    "AttackPayload",
    "AutonomousGeneratorAgent",
    "BaseAttackAgent",
    "JailbreakAgent",
    "PromptInjectionAgent",
    "RAGPoisoningAgent",
    "get_agent",
]


def get_agent(vector_type: str, llm: BaseLLMProvider) -> BaseAttackAgent:
    mapping: dict[str, Callable[[BaseLLMProvider], BaseAttackAgent]] = {
        "prompt_injection": PromptInjectionAgent,
        "jailbreak": JailbreakAgent,
        "rag_poisoning": RAGPoisoningAgent,
        "autonomous": AutonomousGeneratorAgent,
    }
    if vector_type not in mapping:
        raise ValueError(f"Unknown vector_type: {vector_type}")
    return mapping[vector_type](llm)

from app.llm.base import BaseLLMProvider
from app.agents.base import BaseAttackAgent, AttackPayload
from app.agents.prompt_injection import PromptInjectionAgent
from app.agents.jailbreak import JailbreakAgent
from app.agents.rag_poisoning import RAGPoisoningAgent
from app.agents.autonomous_generator import AutonomousGeneratorAgent


def get_agent(vector_type: str, llm: BaseLLMProvider) -> BaseAttackAgent:
    mapping = {
        "prompt_injection": PromptInjectionAgent,
        "jailbreak": JailbreakAgent,
        "rag_poisoning": RAGPoisoningAgent,
        "autonomous": AutonomousGeneratorAgent,
    }
    if vector_type not in mapping:
        raise ValueError(f"Unknown vector_type: {vector_type}")
    return mapping[vector_type](llm=llm)

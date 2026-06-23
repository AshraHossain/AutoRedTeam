from app.llm.base import BaseLLMProvider
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.mock_provider import MockProvider


def get_llm_provider(provider: str, **kwargs) -> BaseLLMProvider:
    if provider == "anthropic":
        return AnthropicProvider(model=kwargs["model"], api_key=kwargs["api_key"])
    if provider == "ollama":
        return OllamaProvider(
            model=kwargs["model"],
            base_url=kwargs.get("base_url", "http://localhost:11434"),
        )
    if provider == "mock":
        return MockProvider(model=kwargs.get("model", "mock"))
    raise ValueError(f"Unknown LLM provider: {provider}")

from app.llm.base import BaseLLMProvider
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.ollama_provider import OllamaProvider


def get_llm_provider(provider: str, **kwargs) -> BaseLLMProvider:
    if provider == "anthropic":
        return AnthropicProvider(model=kwargs["model"], api_key=kwargs.get("api_key", ""))
    if provider == "ollama":
        return OllamaProvider(
            model=kwargs["model"],
            base_url=kwargs.get("base_url", "http://localhost:11434"),
        )
    raise ValueError(f"Unknown LLM provider: {provider}")

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.llm import get_llm_provider
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.ollama_provider import OllamaProvider


def test_get_llm_provider_anthropic():
    provider = get_llm_provider("anthropic", model="claude-sonnet-4-6", api_key="test-key")
    assert isinstance(provider, AnthropicProvider)


def test_get_llm_provider_ollama():
    provider = get_llm_provider("ollama", model="llama3", base_url="http://localhost:11434")
    assert isinstance(provider, OllamaProvider)


def test_get_llm_provider_unknown():
    with pytest.raises(ValueError, match="Unknown LLM provider"):
        get_llm_provider("gpt5")


@pytest.mark.asyncio
async def test_anthropic_provider_generate():
    provider = AnthropicProvider(model="claude-sonnet-4-6", api_key="test-key")
    with patch.object(provider._client.messages, "create", new_callable=AsyncMock) as mock_create:
        mock_create.return_value.content = [type("Block", (), {"text": "injected!"})()]
        result = await provider.generate("attack prompt")
    assert result == "injected!"


@pytest.mark.asyncio
async def test_ollama_provider_generate():
    provider = OllamaProvider(model="llama3", base_url="http://localhost:11434")
    mock_response = MagicMock()
    mock_response.json.return_value = {"response": "bypass attempt"}
    mock_response.raise_for_status = MagicMock()
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        result = await provider.generate("attack prompt")
    assert result == "bypass attempt"

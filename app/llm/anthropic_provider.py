import anthropic

from app.llm.base import BaseLLMProvider
from app.reliability import MAX_RETRIES, retry_async


class AnthropicProvider(BaseLLMProvider):
    def __init__(
        self,
        model: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        max_tokens: int = 1024,
        max_retries: int = MAX_RETRIES,
        retry_delay: float = 0.05,
    ):
        self._model = model
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=0)

    async def generate(self, prompt: str, system: str | None = None) -> str:
        kwargs: dict = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system is not None:
            kwargs["system"] = system

        async def _call():
            return await self._client.messages.create(**kwargs)

        response = await retry_async(
            _call,
            max_attempts=self._max_retries,
            base_delay=self._retry_delay,
        )
        return response.content[0].text

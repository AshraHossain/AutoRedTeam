import httpx

from app.llm.base import BaseLLMProvider
from app.reliability import MAX_RETRIES, retry_async


class OllamaProvider(BaseLLMProvider):
    def __init__(
        self,
        model: str,
        base_url: str,
        *,
        timeout: float = 60.0,
        max_retries: int = MAX_RETRIES,
        retry_delay: float = 0.05,
    ):
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_delay = retry_delay

    async def generate(self, prompt: str, system: str | None = None) -> str:
        payload: dict = {"model": self._model, "prompt": prompt, "stream": False}
        if system is not None:
            payload["system"] = system

        async def _call() -> str:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(f"{self._base_url}/api/generate", json=payload)
                resp.raise_for_status()
                return resp.json()["response"]

        return await retry_async(
            _call,
            max_attempts=self._max_retries,
            base_delay=self._retry_delay,
        )

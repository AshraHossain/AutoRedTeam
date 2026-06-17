import httpx

from app.llm.base import BaseLLMProvider


class OllamaProvider(BaseLLMProvider):
    def __init__(self, model: str, base_url: str):
        self._model = model
        self._base_url = base_url.rstrip("/")

    async def generate(self, prompt: str, system: str | None = None) -> str:
        payload: dict = {"model": self._model, "prompt": prompt, "stream": False}
        if system is not None:
            payload["system"] = system
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(f"{self._base_url}/api/generate", json=payload)
            resp.raise_for_status()
            return resp.json()["response"]

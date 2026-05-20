import httpx
import json
from .base import LLMProvider, Message, ChatResult, StreamChunk, Usage, ModelInfo
from typing import AsyncIterator


class OpenAICompatProvider(LLMProvider):
    """Adapter for Ollama, LM Studio, vLLM, and any OpenAI-compatible endpoint."""
    name: str = "openai_compat"

    def __init__(self, api_key: str = "ollama", base_url: str = "http://localhost:11434/v1"):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._chat_url = f"{self._base_url}/chat/completions"
        self._models_url = f"{self._base_url}/models"

    async def chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=60) -> ChatResult:
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=False)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"})
            resp.raise_for_status()
            data = resp.json()
            choice = data["choices"][0]["message"]
            usage = Usage(**data.get("usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}))
            return ChatResult(content=choice["content"],
                finish_reason=choice.get("finish_reason", "stop"),
                usage=usage, model=data.get("model", model))

    async def stream_chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=120) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=True)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"}) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[len("data: "):]
                    if data_str == "[DONE]":
                        break
                    chunk_data = json.loads(data_str)
                    delta = chunk_data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield StreamChunk(content=content,
                            index=chunk_data.get("choices", [{}])[0].get("index", 0))
                    if "usage" in chunk_data and chunk_data["usage"]:
                        yield StreamChunk(content="", index=-1, usage=Usage(**chunk_data["usage"]), finish_reason="stop")

    def count_tokens(self, messages, model):
        return sum(int(len(m.content.split()) * 0.75) + 3 for m in messages)

    def supported_models(self):
        return [ModelInfo(id="local-model", display_name="Local Model", context_window=4096, max_output_tokens=1024)]

    def _build_payload(self, messages, model, temperature, max_tokens, stream):
        return {"model": model, "messages": [{"role": m.role, "content": m.content} for m in messages],
                "temperature": temperature, "max_tokens": max_tokens, "stream": stream}

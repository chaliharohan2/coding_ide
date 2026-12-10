"""Client for the local model.

Talks to any OpenAI-compatible /v1/chat/completions endpoint (vLLM, llama.cpp
server, Ollama, LM Studio...). Text only: we never send images, so this works
with a language-only vLLM deployment.
"""
from __future__ import annotations

import json
from typing import AsyncIterator, Protocol

import httpx

from . import config


class LLMError(Exception):
    pass


class LLM(Protocol):
    name: str

    def stream(self, messages: list[dict]) -> AsyncIterator[tuple[str, str]]:
        """Yields ("content" | "reasoning", text_delta)."""
        ...


class OpenAICompatibleLLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        if not self.base_url.endswith("/v1"):
            self.base_url += "/v1"
        self.api_key = api_key
        self.model = model
        self.name = model or "(server default)"

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def resolve_model(self, client: httpx.AsyncClient) -> str:
        if self.model:
            return self.model
        r = await client.get(f"{self.base_url}/models", headers=self._headers())
        r.raise_for_status()
        self.model = r.json()["data"][0]["id"]
        self.name = self.model
        return self.model

    async def stream(self, messages: list[dict]) -> AsyncIterator[tuple[str, str]]:
        timeout = httpx.Timeout(config.LLM_TIMEOUT, connect=15)
        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                model = await self.resolve_model(client)
            except Exception as e:
                raise LLMError(f"Cannot reach the model server at {self.base_url}: {e}") from e
            body: dict = {
                "model": model,
                "messages": messages,
                "temperature": config.LLM_TEMPERATURE,
                "max_tokens": config.LLM_MAX_TOKENS,
                "stream": True,
            }
            if config.LLM_ENABLE_THINKING is not None:
                body["chat_template_kwargs"] = {"enable_thinking": config.LLM_ENABLE_THINKING}
            try:
                async with client.stream("POST", f"{self.base_url}/chat/completions",
                                         headers=self._headers(), json=body) as r:
                    if r.status_code >= 400:
                        text = (await r.aread()).decode(errors="replace")
                        raise LLMError(f"Model server returned {r.status_code}: {text[:500]}")
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if not chunk.get("choices"):
                            continue
                        delta = chunk["choices"][0].get("delta") or {}
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                        if reasoning:
                            yield "reasoning", reasoning
                        if delta.get("content"):
                            yield "content", delta["content"]
            except httpx.HTTPError as e:
                raise LLMError(f"Connection to the model failed: {e}") from e

    async def ping(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                model = await self.resolve_model(client)
                return {"ok": True, "model": model, "url": self.base_url}
        except Exception as e:
            return {"ok": False, "error": str(e), "url": self.base_url}


def make_llm(workspace=None) -> LLM:
    if config.LLM_PROVIDER == "mock":
        from .mock_llm import MockLLM
        return MockLLM(workspace)
    return OpenAICompatibleLLM(config.LLM_BASE_URL, config.LLM_API_KEY, config.LLM_MODEL)

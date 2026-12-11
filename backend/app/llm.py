"""Minimal client for any OpenAI-compatible chat completions server (Ollama, llama.cpp server, KoboldCpp, OpenRouter)."""

import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class ToolsUnsupported(LLMError):
    """The server or the model does not accept function tools."""


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


class LLM(Protocol):
    def stream_chat(
        self, model: str, messages: list[dict[str, str]], *, stop: list[str], max_tokens: int, temperature: float
    ) -> AsyncIterator[str]: ...

    async def complete(
        self, model: str, messages: list[dict[str, str]], *, max_tokens: int = 400, temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str: ...

    async def complete_tools(
        self, model: str, messages: list[dict[str, str]], tools: list[dict[str, Any]], *, max_tokens: int = 300,
        temperature: float = 0.2,
    ) -> tuple[str, list[ToolCall]]: ...

    async def list_models(self) -> list[str]: ...


class OpenAICompatLLM:
    def __init__(self, base_url: str, api_key: str = "", timeout: float = 300.0, reasoning_effort: str = ""):
        self.base_url = base_url.rstrip("/")
        # Thinking models (Gemma 4, Qwen 3…) otherwise spend the reply budget on hidden reasoning.
        self.extra: dict[str, Any] = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0), headers=headers)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def stream_chat(
        self, model: str, messages: list[dict[str, str]], *, stop: list[str], max_tokens: int, temperature: float = 0.8
    ) -> AsyncIterator[str]:
        body = {
            "model": model, "messages": messages, "stream": True, "stop": stop[:4],
            "max_tokens": max_tokens, "temperature": temperature, **self.extra,
        }
        try:
            async with self._client.stream("POST", f"{self.base_url}/chat/completions", json=body) as resp:
                if resp.status_code >= 400:
                    text = (await resp.aread()).decode(errors="replace")
                    raise LLMError(f"LLM server returned {resp.status_code}: {text[:300]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        continue
                    choices = chunk.get("choices") or []
                    if choices:
                        delta = (choices[0].get("delta") or {}).get("content")
                        if delta:
                            yield delta
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach LLM server at {self.base_url}: {e}") from e

    async def complete(
        self, model: str, messages: list[dict[str, str]], *, max_tokens: int = 400, temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        body: dict[str, Any] = {
            "model": model, "messages": messages, "stream": False, "max_tokens": max_tokens, "temperature": temperature,
            **self.extra,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            resp = await self._client.post(f"{self.base_url}/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach LLM server at {self.base_url}: {e}") from e
        if resp.status_code >= 400:
            raise LLMError(f"LLM server returned {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"Unexpected LLM response: {resp.text[:300]}") from e

    async def complete_tools(
        self, model: str, messages: list[dict[str, str]], tools: list[dict[str, Any]], *, max_tokens: int = 300,
        temperature: float = 0.2,
    ) -> tuple[str, list[ToolCall]]:
        """One non-streaming call with function tools. Returns the text and the tool calls the model made.

        Raises ToolsUnsupported when the server or model rejects tools, so callers can fall back.
        """
        body: dict[str, Any] = {
            "model": model, "messages": messages, "tools": tools, "stream": False,
            "max_tokens": max_tokens, "temperature": temperature, **self.extra,
        }
        try:
            resp = await self._client.post(f"{self.base_url}/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach LLM server at {self.base_url}: {e}") from e
        if resp.status_code >= 400:
            if "tool" in resp.text.lower():
                raise ToolsUnsupported(f"Model does not support tools: {resp.text[:200]}")
            raise LLMError(f"LLM server returned {resp.status_code}: {resp.text[:300]}")
        try:
            msg = resp.json()["choices"][0]["message"]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"Unexpected LLM response: {resp.text[:300]}") from e
        calls: list[ToolCall] = []
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    args = {}
            calls.append(ToolCall(name=str(fn.get("name") or ""), arguments=args if isinstance(args, dict) else {}))
        return msg.get("content") or "", calls

    async def list_models(self) -> list[str]:
        try:
            resp = await self._client.get(f"{self.base_url}/models", timeout=5.0)
            resp.raise_for_status()
            return sorted(m["id"] for m in resp.json().get("data", []))
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise LLMError(f"Cannot list models: {e}") from e


async def unload_ollama_model(ollama_url: str, model: str) -> None:
    """Free VRAM before image generation. Best effort: ignored if the backend is not Ollama."""
    if not ollama_url:
        return
    try:
        async with httpx.AsyncClient(timeout=15.0) as c:
            await c.post(f"{ollama_url.rstrip('/')}/api/generate", json={"model": model, "keep_alive": 0})
    except httpx.HTTPError as e:
        log.debug("Ollama unload skipped: %s", e)


_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model reply (tolerates code fences and chatter)."""
    m = _JSON_OBJ_RE.search(text or "")
    if not m:
        return {}
    try:
        value = json.loads(m.group(0))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}

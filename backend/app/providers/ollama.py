"""Ollama adapter: talks to a local Ollama server over its HTTP API.

Ollama streams chat replies as NDJSON (one JSON object per line):
    {"message": {"role": "assistant", "content": "Hel"}, "done": false}
    {"message": {"role": "assistant", "content": "lo"},  "done": false}
    {"done": true, ...stats}
API reference: https://github.com/ollama/ollama/blob/main/docs/api.md
"""

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx

from app.providers.base import (
    ChatMessage,
    LLMProvider,
    ModelInfo,
    ProviderError,
    StreamItem,
    ToolCall,
    ToolSpec,
)


def _to_ollama_message(message: ChatMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        out["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.arguments}} for c in message.tool_calls
        ]
    if message.role == "tool" and message.name:
        out["tool_name"] = message.name
    return out


def is_embedding_model(model: dict[str, Any]) -> bool:
    """Embedding models (e.g. nomic-embed-text) can't chat, so keep them out of the model picker."""
    families = set((model.get("details") or {}).get("families") or [])
    return "embed" in model["name"].lower() or bool(families & {"bert", "nomic-bert"})


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        # Fail fast if Ollama isn't running (connect), but allow slow generation (read).
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)
        # Tests inject httpx.MockTransport here instead of hitting a real server.
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url, timeout=self._timeout, transport=self._transport
        )

    async def list_models(self) -> list[ModelInfo]:
        try:
            async with self._client() as client:
                response = await client.get("/api/tags")
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPError as exc:
            raise ProviderError(self._unreachable_message(exc)) from exc

        return [
            ModelInfo(
                id=model["name"],
                name=model["name"].removesuffix(":latest"),
                provider=self.name,
                size_bytes=model.get("size"),
            )
            for model in data.get("models", [])
            if not is_embedding_model(model)
        ]

    async def stream_chat(
        self, model: str, messages: list[ChatMessage], tools: list[ToolSpec] | None = None
    ) -> AsyncIterator[StreamItem]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [_to_ollama_message(m) for m in messages],
            "stream": True,
        }
        if tools:
            payload["tools"] = [
                {"type": "function", "function": t.model_dump()} for t in tools
            ]
        try:
            async with (
                self._client() as client,
                client.stream("POST", "/api/chat", json=payload) as response,
            ):
                if response.status_code != 200:
                    body = (await response.aread()).decode(errors="replace")
                    raise ProviderError(self._error_from_body(body, response.status_code))

                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise ProviderError(f"Ollama error: {chunk['error']}")
                    message = chunk.get("message", {})
                    if message.get("content"):
                        yield message["content"]
                    # Ollama sends each tool call complete (arguments already parsed).
                    for call in message.get("tool_calls") or []:
                        function = call.get("function", {})
                        yield ToolCall(
                            id=call.get("id") or f"call_{uuid4().hex[:12]}",
                            name=function.get("name", ""),
                            arguments=function.get("arguments") or {},
                        )
                    if chunk.get("done"):
                        break
        except httpx.HTTPError as exc:
            raise ProviderError(self._unreachable_message(exc)) from exc
        except json.JSONDecodeError as exc:
            raise ProviderError("Ollama returned a malformed response.") from exc

    def _unreachable_message(self, exc: httpx.HTTPError) -> str:
        if isinstance(exc, httpx.ConnectError):
            return f"Could not connect to Ollama at {self._base_url}. Is Ollama running?"
        if isinstance(exc, httpx.TimeoutException):
            return "Ollama took too long to respond."
        return f"Ollama request failed: {exc}"

    @staticmethod
    def _error_from_body(body: str, status: int) -> str:
        try:
            detail = json.loads(body).get("error", body)
        except json.JSONDecodeError:
            detail = body or "no details"
        if "does not support tools" in str(detail):
            return f"This model can't use tools ({detail}). Turn Tools off or pick another model."
        return f"Ollama error ({status}): {detail}"

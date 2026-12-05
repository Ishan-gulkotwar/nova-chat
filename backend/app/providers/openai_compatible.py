"""Adapter for any OpenAI-compatible API: OpenAI, Groq, OpenRouter, Together, LM Studio...

These all implement the same two endpoints:
    GET  {base_url}/models
    POST {base_url}/chat/completions   with "stream": true, which answers with SSE:
        data: {"choices": [{"delta": {"content": "Hel"}}]}
        data: {"choices": [{"delta": {"content": "lo"}}]}
        data: [DONE]
"""

import json
from collections.abc import AsyncIterator
from typing import Any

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
from app.providers.http import error_detail, raise_for_status, transport_error
from app.providers.sse import iter_sse

# /models also lists speech, image and embedding models; hide the ones that can't chat.
# The list is a heuristic: OpenAI-style APIs don't say which models can chat.
NON_CHAT_MARKERS = (
    "whisper",
    "tts",
    "orpheus",
    "playai",  # speech-to-text / text-to-speech
    "embedding",
    "embed",
    "dall-e",
    "image",  # embeddings / image generation
    "moderation",
    "guard",
    "transcribe",
    "audio",
    "realtime",
    "search",
)


def _parse_arguments(raw: str) -> dict[str, Any]:
    """Models occasionally emit invalid JSON; the tool then reports the problem back to them."""
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {"__invalid_json__": raw[:500]}
    return parsed if isinstance(parsed, dict) else {"value": parsed}


def _to_openai_message(message: ChatMessage) -> dict[str, Any]:
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    out: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        out["content"] = message.content or None
        out["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in message.tool_calls
        ]
    return out


def is_chat_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return not any(marker in lowered for marker in NON_CHAT_MARKERS)


class OpenAICompatibleProvider(LLMProvider):
    name = "openai"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        display_name: str = "OpenAI-compatible",
        timeout_seconds: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._display_name = display_name
        self._timeout = httpx.Timeout(timeout_seconds, connect=10.0)
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        return httpx.AsyncClient(
            base_url=self._base_url, headers=headers, timeout=self._timeout, transport=self._transport
        )

    async def list_models(self) -> list[ModelInfo]:
        try:
            async with self._client() as client:
                response = await client.get("/models")
                await raise_for_status(response, self._display_name)
                data = response.json()
        except httpx.HTTPError as exc:
            raise transport_error(exc, self._display_name, self._base_url) from exc

        ids = sorted(m["id"] for m in data.get("data", []) if is_chat_model(m["id"]))
        return [ModelInfo(id=model_id, name=model_id, provider=self.name) for model_id in ids]

    async def stream_chat(
        self, model: str, messages: list[ChatMessage], tools: list[ToolSpec] | None = None
    ) -> AsyncIterator[StreamItem]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [_to_openai_message(m) for m in messages],
            "stream": True,
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t.model_dump()} for t in tools]
        # Tool calls arrive in fragments (the JSON arguments a few characters at a
        # time), keyed by index. Collect them and emit each one when the stream ends.
        partial_calls: dict[int, dict[str, str]] = {}
        try:
            async with (
                self._client() as client,
                client.stream("POST", "/chat/completions", json=payload) as response,
            ):
                await raise_for_status(response, self._display_name)
                async for event in iter_sse(response):
                    if event.data == "[DONE]":
                        break
                    chunk = json.loads(event.data)
                    if "error" in chunk:
                        raise ProviderError(f"{self._display_name} error: {error_detail(json.dumps(chunk))}")
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            yield delta["content"]
                        for fragment in delta.get("tool_calls") or []:
                            call = partial_calls.setdefault(
                                fragment.get("index", 0), {"id": "", "name": "", "arguments": ""}
                            )
                            function = fragment.get("function") or {}
                            call["id"] = fragment.get("id") or call["id"]
                            call["name"] += function.get("name") or ""
                            call["arguments"] += function.get("arguments") or ""
                for index in sorted(partial_calls):
                    call = partial_calls[index]
                    yield ToolCall(
                        id=call["id"] or f"call_{index}",
                        name=call["name"],
                        arguments=_parse_arguments(call["arguments"]),
                    )
        except httpx.HTTPError as exc:
            raise transport_error(exc, self._display_name, self._base_url) from exc
        except json.JSONDecodeError as exc:
            raise ProviderError(f"{self._display_name} returned a malformed response.") from exc

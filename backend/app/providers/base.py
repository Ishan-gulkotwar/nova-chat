"""The provider-agnostic interface every LLM backend implements."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel, Field

Role = Literal["system", "user", "assistant", "tool"]


class ToolCall(BaseModel):
    """The model asking us to run a tool. `arguments` is already-parsed JSON."""

    id: str  # matches the tool result back to this call
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolSpec(BaseModel):
    """A tool the model may call, described with a JSON Schema for its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


class ChatMessage(BaseModel):
    """One turn of a conversation, in the shape every provider understands.

    Tool calling adds two shapes:
      * an assistant message with `tool_calls` (the model asked for tools)
      * a "tool" message carrying one result, linked by `tool_call_id`
    Each adapter translates these into its vendor's wire format.
    """

    role: Role
    content: str = Field(default="", max_length=200_000)
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None  # the tool's name, on "tool" messages


class ModelInfo(BaseModel):
    """A model the user can pick in the UI.

    A model is identified by the pair (provider, id): two providers can offer
    models with the same id, e.g. "llama-3.3-70b" on Groq and on OpenRouter.
    """

    id: str  # the provider's own model identifier, e.g. "llama3.2:latest"
    name: str  # human-friendly label
    provider: str  # id of the configured provider that serves it, e.g. "ollama"
    provider_name: str = ""  # display name of that provider, e.g. "Groq"
    size_bytes: int | None = None


class ProviderError(Exception):
    """An upstream LLM provider failed: unreachable, unknown model, bad response, etc.

    The message is safe to show to the user.
    """


# What stream_chat yields: text as it's generated, and (only when tools were
# offered) the tool calls the model decided to make, once each is complete.
StreamItem = str | ToolCall


class LLMProvider(ABC):
    """Adapter interface. One subclass per vendor."""

    name: str

    @abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Return the models this provider can serve right now."""

    @abstractmethod
    def stream_chat(
        self, model: str, messages: list[ChatMessage], tools: list[ToolSpec] | None = None
    ) -> AsyncIterator[StreamItem]:
        """Yield the reply as text chunks as soon as they arrive, plus any tool calls.

        Implementations are async generators. If the consumer stops iterating
        (e.g. the user pressed Stop), the generator is closed, which must close
        the upstream connection so the model stops generating.
        """

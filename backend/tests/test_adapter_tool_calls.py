"""Tool calling in each adapter: tools are offered in the vendor's format, calls are parsed
back into ToolCall objects, and tool results are sent in the shape each vendor expects."""

import json

import httpx

from app.providers import ChatMessage, ToolCall, ToolSpec
from app.providers.anthropic import AnthropicProvider, to_anthropic_payload
from app.providers.ollama import OllamaProvider
from app.providers.openai_compatible import OpenAICompatibleProvider

CALC = ToolSpec(
    name="calculator",
    description="Evaluate arithmetic",
    parameters={
        "type": "object",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
    },
)

# A full round trip: question, the model's tool request, our result.
HISTORY = [
    ChatMessage(role="user", content="What is 6*7?"),
    ChatMessage(
        role="assistant",
        content="",
        tool_calls=[ToolCall(id="call_1", name="calculator", arguments={"expression": "6*7"})],
    ),
    ChatMessage(role="tool", content="42", tool_call_id="call_1", name="calculator"),
]


def sse(*events: tuple[str | None, object]) -> str:
    return "".join(
        (f"event: {e}\n" if e else "") + f"data: {d if isinstance(d, str) else json.dumps(d)}\n\n"
        for e, d in events
    )


async def collect(provider, messages, tools):  # type: ignore[no-untyped-def]
    return [item async for item in provider.stream_chat("m", messages, tools)]


# ---- OpenAI-compatible ------------------------------------------------------------


async def test_openai_assembles_fragmented_tool_calls() -> None:
    body = sse(
        (
            None,
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_a",
                                    "function": {"name": "calcu", "arguments": '{"expr'},
                                }
                            ]
                        }
                    }
                ]
            },
        ),
        (
            None,
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"name": "lator", "arguments": 'ession": "6*7"}'}}
                            ]
                        }
                    }
                ]
            },
        ),
        (None, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        (None, "[DONE]"),
    )
    sent: dict = {}  # type: ignore[type-arg]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, text=body)

    provider = OpenAICompatibleProvider("https://x.test/v1", "k", transport=httpx.MockTransport(handler))
    items = await collect(provider, HISTORY, [CALC])

    assert items == [ToolCall(id="call_a", name="calculator", arguments={"expression": "6*7"})]
    assert sent["tools"][0] == {"type": "function", "function": CALC.model_dump()}
    assistant, tool = sent["messages"][1], sent["messages"][2]
    assert assistant["content"] is None
    assert assistant["tool_calls"][0]["function"] == {
        "name": "calculator",
        "arguments": '{"expression": "6*7"}',
    }
    assert tool == {"role": "tool", "tool_call_id": "call_1", "content": "42"}


async def test_openai_invalid_tool_json_is_flagged_not_crashed() -> None:
    body = sse(
        (
            None,
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "c",
                                    "function": {"name": "calculator", "arguments": "{not json"},
                                }
                            ]
                        }
                    }
                ]
            },
        ),
        (None, "[DONE]"),
    )
    provider = OpenAICompatibleProvider(
        "https://x.test/v1", "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))
    )
    [call] = await collect(provider, HISTORY[:1], [CALC])
    assert call.arguments == {"__invalid_json__": "{not json"}


# ---- Ollama -------------------------------------------------------------------------


async def test_ollama_tool_calls_and_messages() -> None:
    lines = [
        {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "calculator", "arguments": {"expression": "6*7"}}}],
            },
            "done": False,
        },
        {"message": {"role": "assistant", "content": ""}, "done": True},
    ]
    sent: dict = {}  # type: ignore[type-arg]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, text="\n".join(json.dumps(line) for line in lines))

    provider = OllamaProvider("http://ollama.test", transport=httpx.MockTransport(handler))
    [call] = await collect(provider, HISTORY, [CALC])

    assert (call.name, call.arguments) == ("calculator", {"expression": "6*7"})
    assert call.id.startswith("call_")  # Ollama may omit ids; we generate one
    assert sent["tools"] == [{"type": "function", "function": CALC.model_dump()}]
    assert sent["messages"][1]["tool_calls"] == [
        {"function": {"name": "calculator", "arguments": {"expression": "6*7"}}}
    ]
    assert sent["messages"][2] == {"role": "tool", "content": "42", "tool_name": "calculator"}


async def test_ollama_model_without_tool_support_gets_a_helpful_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "registry/gemma does not support tools"})

    provider = OllamaProvider("http://ollama.test", transport=httpx.MockTransport(handler))
    try:
        await collect(provider, HISTORY[:1], [CALC])
    except Exception as exc:  # noqa: BLE001
        assert "Turn Tools off" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected an error")


# ---- Anthropic -----------------------------------------------------------------------


def test_anthropic_payload_uses_tool_use_and_tool_result_blocks() -> None:
    _, turns = to_anthropic_payload(HISTORY)
    assert turns == [
        {"role": "user", "content": "What is 6*7?"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "call_1", "name": "calculator", "input": {"expression": "6*7"}}
            ],
        },
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "42"}]},
    ]


async def test_anthropic_streams_tool_use_blocks() -> None:
    body = sse(
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Let me compute."},
            },
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": "calculator"},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"expression":'},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": ' "6*7"}'},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ("message_stop", {"type": "message_stop"}),
    )
    sent: dict = {}  # type: ignore[type-arg]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, text=body)

    provider = AnthropicProvider(
        api_key="k", base_url="https://a.test", transport=httpx.MockTransport(handler)
    )
    items = await collect(provider, HISTORY[:1], [CALC])

    assert items == [
        "Let me compute.",
        ToolCall(id="toolu_1", name="calculator", arguments={"expression": "6*7"}),
    ]
    assert sent["tools"] == [
        {"name": "calculator", "description": "Evaluate arithmetic", "input_schema": CALC.parameters}
    ]


async def test_groq_tool_validation_error_is_readable() -> None:
    """Groq returns 400 tool_use_failed when a tool call breaks the schema."""
    body = {
        "error": {
            "message": "tool call validation failed: parameters for tool web_search did not match schema",
            "type": "invalid_request_error",
            "code": "tool_use_failed",
        }
    }
    provider = OpenAICompatibleProvider(
        "https://x.test/v1",
        "k",
        display_name="Groq",
        transport=httpx.MockTransport(lambda r: httpx.Response(400, json=body)),
    )
    try:
        await collect(provider, HISTORY[:1], [CALC])
    except Exception as exc:  # noqa: BLE001
        message = str(exc)
        assert message.startswith("Groq rejected a tool call the model made (tool call validation failed")
        assert "{'" not in message  # no raw Python dict in the UI
    else:  # pragma: no cover
        raise AssertionError("expected an error")

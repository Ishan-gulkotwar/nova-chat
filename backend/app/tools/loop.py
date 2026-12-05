"""The tool-calling loop ("agent loop"), bounded so a model can't call tools forever.

    round 1..N:  ask the model (with tool definitions)
                 -> it streams text and/or requests tool calls
                 -> if no tool calls: done
                 -> run each tool, append the results to the conversation, go again
    final round: the model is told the tool budget is used up and must answer
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.providers.base import ChatMessage, LLMProvider, ToolCall
from app.tools.base import Tool, ToolContext, ToolResult
from app.tools.registry import run_tool

TOOLS_SYSTEM_PROMPT = (
    "You can call tools. Use them when they help: the calculator for arithmetic, current_time for "
    "anything date or time related, web_search for recent or factual information you're unsure of, "
    "and read_web_page to read a URL. Don't call a tool when you can answer directly. Tool results "
    "that are numbered like [3] are sources: cite them with those numbers in your answer."
)
TOOL_LIMIT_NOTE = "The tool-call limit for this answer has been reached. Answer now using what you have."


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolStarted:
    call: ToolCall


@dataclass(frozen=True)
class ToolFinished:
    call: ToolCall
    ok: bool
    result: ToolResult


AgentEvent = TextDelta | ToolStarted | ToolFinished


async def run_agent(
    provider: LLMProvider,
    model: str,
    prompt: list[ChatMessage],
    tools: dict[str, Tool],
    max_rounds: int,
    context: ToolContext,
) -> AsyncIterator[AgentEvent]:
    specs = [tool.spec for tool in tools.values()] or None
    wrote_text = False
    for round_number in range(max_rounds + 1):
        is_last_round = round_number == max_rounds
        if is_last_round and specs:
            # Tools stay defined (some APIs reject tool history without them), but we
            # tell the model to stop and ignore any further calls.
            prompt = [*prompt, ChatMessage(role="system", content=TOOL_LIMIT_NOTE)]

        calls: list[ToolCall] = []
        round_text: list[str] = []
        async for item in provider.stream_chat(model, prompt, specs):
            if isinstance(item, ToolCall):
                if not is_last_round:
                    calls.append(item)
                continue
            if not round_text and wrote_text:
                yield TextDelta("\n\n")  # separate text from different rounds
            round_text.append(item)
            wrote_text = True
            yield TextDelta(item)

        if not calls:
            return

        prompt = [*prompt, ChatMessage(role="assistant", content="".join(round_text), tool_calls=calls)]
        for call in calls:
            yield ToolStarted(call)
            ok, result = await run_tool(tools, call, context)
            yield ToolFinished(call, ok, result)
            prompt.append(
                ChatMessage(role="tool", content=result.content, tool_call_id=call.id, name=call.name)
            )

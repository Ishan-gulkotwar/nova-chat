"""API tests for answers that use tools: the bounded loop, SSE events, persistence, citations."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.conversations import get_tools
from app.providers import ToolCall
from app.tools.base import Tool, ToolContext, ToolResult
from app.tools.calculator import Calculator
from app.tools.clock import CurrentTime
from tests.conftest import FakeEmbedder, FakeProvider
from tests.sse import parse_sse


class FakeSearch(Tool):
    """Returns two numbered web results without touching the network."""

    name = "web_search"
    description = "search"

    from pydantic import BaseModel

    class Args(BaseModel):
        query: str

    async def execute(self, args: Any, context: ToolContext) -> ToolResult:
        sources = []
        for title in ("First result", "Second result"):
            sources.append(
                {
                    "index": context.next_source_index,
                    "kind": "web",
                    "title": title,
                    "url": "https://x.test",
                    "snippet": "s",
                }
            )
            context.next_source_index += 1
        return ToolResult(content="web results", summary=f'Searched "{args.query}"', sources=sources)


def use_tools(app: FastAPI) -> None:
    tools = [Calculator(), CurrentTime(), FakeSearch()]
    app.dependency_overrides[get_tools] = lambda: {t.name: t for t in tools}


def ask(
    client: TestClient, chat_id: str, question: str, use_tools: bool = True
) -> list[tuple[str, dict[str, Any]]]:
    response = client.post(
        f"/api/conversations/{chat_id}/messages/stream",
        json={"content": question, "model": "fake-model", "provider": "fake", "use_tools": use_tools},
    )
    assert response.status_code == 200
    return parse_sse(response.text)


def new_chat(client: TestClient) -> str:
    chat_id: str = client.post("/api/conversations", json={}).json()["id"]
    return chat_id


def test_model_calls_a_tool_and_answers_with_the_result(
    app: FastAPI, client: TestClient, provider: FakeProvider
) -> None:
    use_tools(app)
    provider.script = [
        [ToolCall(id="c1", name="calculator", arguments={"expression": "1250*0.07/12"})],
        ["The monthly interest is about ", "$7.29."],
    ]
    chat = new_chat(client)

    events = ask(client, chat, "Monthly interest on $1250 at 7%?")

    assert [e for e, _ in events] == ["tool_call", "tool_result", "token", "token", "done"]
    assert events[0][1] == {"id": "c1", "name": "calculator", "arguments": {"expression": "1250*0.07/12"}}
    assert events[1][1] == {
        "id": "c1",
        "name": "calculator",
        "ok": True,
        "summary": "1250*0.07/12 = 7.29166666667",
    }

    # Round 2 saw the tool request and its result, linked by id.
    _, second_prompt = provider.calls[1]
    assert second_prompt[-2].tool_calls == [
        ToolCall(id="c1", name="calculator", arguments={"expression": "1250*0.07/12"})
    ]
    assert (second_prompt[-1].role, second_prompt[-1].tool_call_id, second_prompt[-1].content) == (
        "tool",
        "c1",
        "7.29166666667",
    )
    assert second_prompt[0].content.startswith("You can call tools")

    # The tool use is saved with the reply, so it shows after a reload.
    reply = client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert reply["content"] == "The monthly interest is about $7.29."
    assert reply["tool_calls"][0]["summary"] == "1250*0.07/12 = 7.29166666667"


def test_tools_are_only_offered_when_enabled(
    app: FastAPI, client: TestClient, provider: FakeProvider
) -> None:
    use_tools(app)
    ask(client, new_chat(client), "hi", use_tools=False)
    ask(client, new_chat(client), "hi", use_tools=True)

    assert provider.tools_offered[0] is None
    assert {t.name for t in provider.tools_offered[1]} == {"calculator", "current_time", "web_search"}


def test_tool_errors_are_reported_to_the_model_not_raised(
    app: FastAPI, client: TestClient, provider: FakeProvider
) -> None:
    use_tools(app)
    provider.script = [
        [
            ToolCall(id="a", name="calculator", arguments={"expression": "__import__('os')"}),
            ToolCall(id="b", name="delete_everything", arguments={}),
        ],
        ["Sorry, I couldn't compute that."],
    ]

    events = ask(client, new_chat(client), "do bad things")

    results = [data for event, data in events if event == "tool_result"]
    assert [r["ok"] for r in results] == [False, False]
    assert "Unknown tool 'delete_everything'" in results[1]["summary"]
    _, prompt = provider.calls[1]
    assert prompt[-2].content.startswith("Error: Unsupported expression")
    assert events[-1][0] == "done"


def test_tool_rounds_are_bounded(app: FastAPI, client: TestClient, provider: FakeProvider) -> None:
    use_tools(app)
    app.state.settings = app.state.settings.model_copy(update={"tools_max_rounds": 2})
    loop_forever = [ToolCall(id="t", name="current_time", arguments={})]
    provider.script = [loop_forever, loop_forever, [*loop_forever, "Final answer."]]

    events = ask(client, new_chat(client), "what time is it, forever?")

    assert sum(1 for e, _ in events if e == "tool_call") == 2  # third request ignored
    assert len(provider.calls) == 3
    _, last_prompt = provider.calls[-1]
    assert "limit for this answer has been reached" in last_prompt[-1].content
    assert events[-2] == ("token", {"content": "Final answer."})


def test_web_citations_continue_after_document_sources(
    app: FastAPI, client: TestClient, provider: FakeProvider, embedder: FakeEmbedder
) -> None:
    use_tools(app)
    chat = new_chat(client)
    client.post(f"/api/conversations/{chat}/documents", files={"file": ("notes.txt", b"Launch is in March.")})
    provider.script = [
        [ToolCall(id="s", name="web_search", arguments={"query": "launch date"})],
        ["It launches in March [1][2]."],
    ]

    events = ask(client, chat, "When is the launch?")

    batches = [data["sources"] for event, data in events if event == "sources"]
    assert [s["index"] for s in batches[0]] == [1]  # the document
    assert [s["index"] for s in batches[1]] == [2, 3]  # web results continue the numbering
    saved = client.get(f"/api/conversations/{chat}").json()["messages"][-1]["sources"]
    assert [s["index"] for s in saved] == [1, 2]  # result [3] was never cited


def test_text_from_separate_rounds_is_separated(
    app: FastAPI, client: TestClient, provider: FakeProvider
) -> None:
    use_tools(app)
    provider.script = [
        ["Let me check.", ToolCall(id="t", name="current_time", arguments={})],
        ["It is noon."],
    ]
    chat = new_chat(client)

    ask(client, chat, "time?")

    reply = client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert reply["content"] == "Let me check.\n\nIt is noon."


def test_available_tools_endpoint(client: TestClient) -> None:
    names = {t["name"] for t in client.get("/api/tools").json()}
    assert {"calculator", "current_time", "read_web_page"} <= names
    assert "web_search" not in names  # no Tavily key in the test settings

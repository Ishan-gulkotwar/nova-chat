"""Web search through Tavily (https://docs.tavily.com), a search API designed for LLM apps."""

from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

from app.tools.base import Tool, ToolContext, ToolError, ToolResult

TAVILY_URL = "https://api.tavily.com/search"
MAX_RESULTS = 8


class WebSearch(Tool):
    name = "web_search"
    description = (
        "Search the web for current information: news, recent events, prices, documentation, or "
        "anything that may have changed after your training. Returns numbered results; cite them "
        "in your answer like [n]."
    )

    class Args(BaseModel):
        query: str = Field(min_length=2, max_length=400, description="What to search for")
        # No min/max in the schema on purpose: some providers (e.g. Groq) validate tool calls
        # against the schema themselves and fail the whole answer if a model asks for 10.
        # We clamp out-of-range values instead.
        max_results: int = Field(default=5, description="How many results to return (1-8)")

        @field_validator("max_results")
        @classmethod
        def _clamp(cls, value: int) -> int:
            return max(1, min(MAX_RESULTS, value))

    def __init__(self, api_key: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    async def execute(self, args: "WebSearch.Args", context: ToolContext) -> ToolResult:
        payload = {"query": args.query, "max_results": args.max_results, "search_depth": "basic"}
        try:
            async with httpx.AsyncClient(timeout=20, transport=self._transport) as client:
                response = await client.post(
                    TAVILY_URL, json=payload, headers={"Authorization": f"Bearer {self._api_key}"}
                )
        except httpx.HTTPError as exc:
            raise ToolError("The search service could not be reached.") from exc
        if response.status_code in (401, 403):
            raise ToolError("The search service rejected the API key (check TAVILY_API_KEY).")
        if response.status_code == 429 or response.status_code == 432:
            raise ToolError("The search service's usage limit was reached.")
        if not response.is_success:
            raise ToolError(f"The search service returned HTTP {response.status_code}.")

        results: list[dict[str, Any]] = response.json().get("results", [])
        if not results:
            return ToolResult(content="No results found.", summary=f'No results for "{args.query}"')

        sources, blocks = [], []
        for result in results:
            index = context.next_source_index
            context.next_source_index += 1
            url = result.get("url", "")
            title = result.get("title") or urlsplit(url).hostname or url
            snippet = (result.get("content") or "").strip()
            sources.append(
                {"index": index, "kind": "web", "title": title, "url": url, "snippet": snippet[:300]}
            )
            blocks.append(f"[{index}] {title} ({url})\n{snippet}")
        return ToolResult(
            content="\n\n".join(blocks),
            summary=f'Searched "{args.query}" · {len(results)} results',
            sources=sources,
        )

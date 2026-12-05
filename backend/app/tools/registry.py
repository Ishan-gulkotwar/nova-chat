"""Which tools exist on this server, and running one call safely."""

import asyncio
import logging

from app.config import Settings
from app.providers.base import ToolCall
from app.tools.base import Tool, ToolContext, ToolError, ToolResult
from app.tools.calculator import Calculator
from app.tools.clock import CurrentTime
from app.tools.search import WebSearch
from app.tools.web import SafeFetcher, WebPageReader

logger = logging.getLogger(__name__)

TOOL_TIMEOUT_SECONDS = 30


def build_tools(settings: Settings) -> dict[str, Tool]:
    fetcher = SafeFetcher(settings.web_fetch_max_bytes, settings.web_fetch_timeout_seconds)
    tools: list[Tool] = [Calculator(), CurrentTime(), WebPageReader(fetcher)]
    if settings.tavily_api_key and settings.tavily_api_key.get_secret_value():
        tools.append(WebSearch(settings.tavily_api_key.get_secret_value()))
    return {tool.name: tool for tool in tools}


async def run_tool(tools: dict[str, Tool], call: ToolCall, context: ToolContext) -> tuple[bool, ToolResult]:
    """Run one call. Never raises: failures become a message the model can read and react to."""
    tool = tools.get(call.name)
    if tool is None:
        message = f"Unknown tool {call.name!r}. Available: {', '.join(tools)}."
        return False, ToolResult(content=f"Error: {message}", summary=message)
    try:
        return True, await asyncio.wait_for(tool.run(call.arguments, context), TOOL_TIMEOUT_SECONDS)
    except ToolError as exc:
        return False, ToolResult(content=f"Error: {exc}", summary=str(exc))
    except TimeoutError:
        return False, ToolResult(content="Error: the tool timed out.", summary="Timed out")
    except Exception:
        logger.exception("Tool %s failed", call.name)
        return False, ToolResult(
            content="Error: the tool failed unexpectedly.", summary="Failed unexpectedly"
        )

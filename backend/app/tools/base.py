"""The interface every tool implements."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from app.providers.base import ToolSpec

MAX_RESULT_CHARS = 12_000  # keep tool output from flooding the model's context


class ToolError(Exception):
    """A problem the model should be told about (bad input, blocked URL, no results...)."""


@dataclass
class ToolContext:
    """Per-answer state shared by tool calls, e.g. the next free citation number."""

    next_source_index: int = 1


@dataclass
class ToolResult:
    content: str  # what the model reads
    summary: str  # one line for the UI, e.g. "6*7 = 42"
    sources: list[dict[str, Any]] = field(default_factory=list)  # citations (web pages)


class Tool(ABC):
    name: ClassVar[str]
    description: ClassVar[str]
    Args: ClassVar[type[BaseModel]]  # pydantic model = argument validation + JSON Schema

    @property
    def spec(self) -> ToolSpec:
        schema = self.Args.model_json_schema()
        schema.pop("title", None)
        return ToolSpec(name=self.name, description=self.description, parameters=schema)

    async def run(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        if "__invalid_json__" in arguments:
            raise ToolError("Your arguments were not valid JSON. Call the tool again with a JSON object.")
        try:
            args = self.Args.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()
            )
            raise ToolError(f"Invalid arguments: {problems}") from exc
        result = await self.execute(args, context)
        if len(result.content) > MAX_RESULT_CHARS:
            result.content = result.content[:MAX_RESULT_CHARS] + "\n[...truncated]"
        return result

    @abstractmethod
    async def execute(self, args: Any, context: ToolContext) -> ToolResult: ...

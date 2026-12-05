"""Current date and time, so the model doesn't guess from its training cutoff."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolError, ToolResult


class CurrentTime(Tool):
    name = "current_time"
    description = (
        "Get the current date and time, optionally in a specific IANA time zone such as "
        "'America/New_York', 'Europe/London' or 'Asia/Kolkata'. Use it whenever the answer depends "
        "on today's date or the current time."
    )

    class Args(BaseModel):
        timezone: str = Field(default="UTC", max_length=64, description="IANA time zone name")

    async def execute(self, args: "CurrentTime.Args", context: ToolContext) -> ToolResult:
        try:
            zone = ZoneInfo(args.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ToolError(
                f"Unknown time zone {args.timezone!r}. Use an IANA name like 'Europe/Paris'."
            ) from exc
        now = datetime.now(UTC).astimezone(zone)
        readable = now.strftime("%A, %B %d, %Y, %H:%M:%S %Z")
        return ToolResult(
            content=f"{readable} (ISO 8601: {now.isoformat(timespec='seconds')})", summary=readable
        )

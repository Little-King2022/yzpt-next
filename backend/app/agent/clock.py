"""Real-time clock for the Agent: a tool plus a per-request system-prompt line.

The model has no clock of its own. Every model request gets the current local time injected
into the instructions, and `get_current_datetime` returns a fresh reading (optionally in another
IANA time zone) for long runs or time-zone questions.
"""

from __future__ import annotations

from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel
from pydantic_ai import ModelRetry
from pydantic_ai.toolsets import FunctionToolset

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


class CurrentDatetime(BaseModel):
    iso: str
    date: str
    time: str
    weekday: str
    timezone: str
    utc_offset: str
    utc_iso: str
    unix_seconds: int


def _offset(value: datetime) -> str:
    text = value.strftime("%z")
    return f"{text[:3]}:{text[3:]}" if text else "+00:00"


def _zone(name: str | None) -> tuple[tzinfo, str]:
    if not name:
        local = datetime.now().astimezone()
        return local.tzinfo or timezone.utc, local.tzname() or "local"
    if name.upper() in {"UTC", "GMT", "Z"}:
        return timezone.utc, "UTC"
    try:
        return ZoneInfo(name), name
    except (ZoneInfoNotFoundError, ValueError):
        raise ModelRetry(
            f"Unknown time zone '{name}'. Use an IANA name such as Asia/Shanghai or America/New_York."
        ) from None


def read_clock(zone_name: str | None = None) -> CurrentDatetime:
    zone, label = _zone(zone_name)
    value = datetime.now(zone)
    return CurrentDatetime(
        iso=value.isoformat(timespec="seconds"),
        date=value.strftime("%Y-%m-%d"),
        time=value.strftime("%H:%M:%S"),
        weekday=WEEKDAYS[value.weekday()],
        timezone=label,
        utc_offset=_offset(value),
        utc_iso=value.astimezone(timezone.utc).isoformat(timespec="seconds"),
        unix_seconds=int(value.timestamp()),
    )


def clock_instruction() -> str:
    """One line for the system prompt; evaluated on every model request so it stays current."""
    now = read_clock()
    return (
        f"Current date and time: {now.date} {now.time[:5]} {now.weekday} "
        f"(local time zone {now.timezone}, UTC{now.utc_offset}). Use it for relative dates such as "
        "today, yesterday or this week. For another time zone or a fresh reading during a long "
        "task, call get_current_datetime. Never guess the date or time."
    )


def clock_tools() -> FunctionToolset:
    tools = FunctionToolset()

    @tools.tool_plain
    def get_current_datetime(timezone_name: str | None = None) -> CurrentDatetime:
        """Read the real-time clock of the machine running the application.

        Omit timezone_name for the user's local time zone; pass an IANA name (Asia/Shanghai,
        America/New_York, UTC) for another one. Returns date, time, weekday, UTC offset and ISO
        timestamps. This is the only reliable source of the current date and time.
        """
        return read_clock(timezone_name)

    return tools

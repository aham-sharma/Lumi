"""
jarvis/plugins/datetime_plugin.py — Time, date, world clock, and scheduling helpers.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..core.config import cfg
from ..core.plugin import Plugin


class DateTimePlugin(Plugin):
    name = "datetime"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "get_time",
                "description": "Get the current time, optionally in another timezone or city.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "timezone": {
                            "type": "string",
                            "description": "IANA timezone name, e.g. 'America/New_York', 'Europe/London'. Omit for local time.",
                        },
                    },
                },
            },
            {
                "name": "get_date",
                "description": "Get today's date and day of week.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "convert_time",
                "description": "Convert a specific time from one timezone to another. Use when the user says 'what is X time in Y' or 'convert X IST to CST' or any time-zone conversion question.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "time": {
                            "type": "string",
                            "description": "The time to convert, e.g. '1:30 PM', '13:30', '9:00 AM'.",
                        },
                        "from_timezone": {
                            "type": "string",
                            "description": "Source IANA timezone, e.g. 'Asia/Kolkata' for IST, 'America/Chicago' for CST.",
                        },
                        "to_timezone": {
                            "type": "string",
                            "description": "Target IANA timezone, e.g. 'America/New_York', 'America/Chicago'.",
                        },
                    },
                    "required": ["time", "from_timezone", "to_timezone"],
                },
            },
            {
                "name": "time_until",
                "description": "Calculate how long until a future date/time.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "target": {
                            "type": "string",
                            "description": "Target date/time in natural language, e.g. '2025-12-25' or 'next Monday 9am'",
                        },
                    },
                    "required": ["target"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "get_time":
                return self._time(args.get("timezone"))
            case "get_date":
                return self._date()
            case "convert_time":
                return self._convert_time(args["time"], args["from_timezone"], args["to_timezone"])
            case "time_until":
                return self._time_until(args["target"])
        return "Unknown datetime command."

    def _time(self, tz_name: str | None) -> str:
        if tz_name:
            try:
                tz = ZoneInfo(tz_name)
                now = datetime.now(tz)
                return f"It is {now.strftime('%I:%M %p')} in {tz_name}."
            except ZoneInfoNotFoundError:
                return f"Unknown timezone: {tz_name}. Try e.g. 'America/New_York'."
        local_tz = cfg.get("user", "timezone", default="Asia/Kolkata")
        try:
            now = datetime.now(ZoneInfo(local_tz))
        except Exception:
            now = datetime.now()
        return f"The time is {now.strftime('%I:%M %p')}."

    def _date(self) -> str:
        now = datetime.now()
        return f"Today is {now.strftime('%A, %B %d, %Y')}."

    def _convert_time(self, time_str: str, from_tz: str, to_tz: str) -> str:
        try:
            from dateutil import parser as dparser
            src_tz = ZoneInfo(from_tz)
            dst_tz = ZoneInfo(to_tz)
            today = datetime.now(src_tz).date()
            naive_dt = dparser.parse(time_str, fuzzy=True)
            src_dt = datetime(today.year, today.month, today.day,
                              naive_dt.hour, naive_dt.minute, tzinfo=src_tz)
            dst_dt = src_dt.astimezone(dst_tz)
            return f"{time_str} {from_tz} is {dst_dt.strftime('%I:%M %p')} {to_tz}."
        except ZoneInfoNotFoundError as e:
            return f"Unknown timezone: {e}. Use IANA names like 'Asia/Kolkata', 'America/Chicago'."
        except ImportError:
            return "python-dateutil not installed. pip install python-dateutil"
        except Exception as e:
            return f"Could not convert time: {e}"

    def _time_until(self, target: str) -> str:
        try:
            from dateutil import parser as dparser
            target_dt = dparser.parse(target, fuzzy=True)
            now = datetime.now()
            if target_dt < now:
                target_dt = target_dt.replace(year=now.year + 1)
            delta = target_dt - now
            days  = delta.days
            hours = delta.seconds // 3600
            mins  = (delta.seconds % 3600) // 60
            parts = []
            if days:  parts.append(f"{days} day{'s' if days != 1 else ''}")
            if hours: parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
            if mins:  parts.append(f"{mins} minute{'s' if mins != 1 else ''}")
            return f"{target} is in {', '.join(parts)}." if parts else "That's now!"
        except ImportError:
            return "python-dateutil not installed. pip install python-dateutil"
        except Exception as e:
            return f"Could not parse date '{target}': {e}"

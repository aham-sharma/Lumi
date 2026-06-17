"""
jarvis/plugins/timer.py – Timers, countdowns, and reminders.
"""
from __future__ import annotations

import logging
import re
import threading
from typing import Any

from ..core.activity import log_activity
from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.timer")


def _parse_duration(text: str) -> int:
    """
    Parse natural language duration to seconds.
    Supports: '5 minutes', '1 hour 30 minutes', '45 seconds', '2h', '90s', etc.
    Returns 0 if nothing could be parsed.
    """
    total = 0
    patterns = [
        (r"(\d+)\s*h(?:our)?s?", 3600),
        (r"(\d+)\s*m(?:in(?:ute)?)?s?", 60),
        (r"(\d+)\s*s(?:ec(?:ond)?)?s?", 1),
    ]
    for pattern, multiplier in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            total += int(m.group(1)) * multiplier
    return total


class TimerPlugin(Plugin):
    name = "timer"
    _counter = 0
    _lock = threading.Lock()

    def tools(self) -> list[dict]:
        return [
            {
                "name": "set_timer",
                "description": "Set a timer or reminder. When it fires, Jarvis will speak the message.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "duration": {
                            "type": "string",
                            "description": "Natural language duration, e.g. '5 minutes', '1 hour 30 minutes', '45 seconds'",
                        },
                        "label": {
                            "type": "string",
                            "description": "Optional label/message to say when timer fires, e.g. 'Take a break'",
                            "default": "Timer done",
                        },
                    },
                    "required": ["duration"],
                },
            },
            {
                "name": "cancel_timer",
                "description": "Cancel a running timer by name.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "Label of the timer to cancel"},
                    },
                    "required": ["label"],
                },
            },
            {
                "name": "list_timers",
                "description": "List all active timers.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "set_timer":
                return self._set(args["duration"], args.get("label", "Timer done"))
            case "cancel_timer":
                return self._cancel(args["label"])
            case "list_timers":
                return self._list()
        return "Unknown timer command."

    def _set(self, duration_text: str, label: str) -> str:
        total_seconds = _parse_duration(duration_text)
        if total_seconds <= 0:
            return (
                f"Couldn't understand duration '{duration_text}'. "
                "Try formats like '5 minutes', '1 hour 30 minutes', or '45 seconds'."
            )

        name = cfg.get("user", "name", default="Sir")

        def _fire():
            from ..core.tts import speak
            speak(f"{label}, {name}.")
            state.cancel_timer(label)

        t = threading.Timer(total_seconds, _fire)
        state.add_timer(label, t)
        t.start()
        log_activity("action", "completed", "set_timer", f"Set timer '{label}' for {total_seconds} seconds.", {"label": label, "seconds": total_seconds})

        # FIX: Use a separate variable for building the display string so that
        # total_seconds (used above to start the timer) is never mutated
        remaining = total_seconds
        parts = []
        if remaining >= 3600:
            parts.append(f"{remaining // 3600}h")
            remaining %= 3600
        if remaining >= 60:
            parts.append(f"{remaining // 60}m")
            remaining %= 60
        if remaining:
            parts.append(f"{remaining}s")

        return f"Timer set for {' '.join(parts)}: '{label}'."

    def _cancel(self, label: str) -> str:
        if state.cancel_timer(label):
            log_activity("action", "completed", "cancel_timer", f"Cancelled timer '{label}'.", {"label": label})
            return f"Cancelled timer: {label}."
        timers = state.list_timers()
        matches = [t for t in timers if label.lower() in t.lower()]
        if matches:
            state.cancel_timer(matches[0])
            log_activity("action", "completed", "cancel_timer", f"Cancelled timer '{matches[0]}'.", {"label": matches[0]})
            return f"Cancelled timer: {matches[0]}."
        return f"No timer found matching '{label}'."

    def _list(self) -> str:
        timers = state.list_timers()
        if not timers:
            return "No active timers."
        return "Active timers: " + ", ".join(timers)

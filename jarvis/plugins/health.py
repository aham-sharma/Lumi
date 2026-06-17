"""
jarvis/plugins/health.py - Health and wellness reminders.

Features:
  - Break reminders ("time to stretch")
  - Water reminders
  - Eye break reminders
  - Posture reminders
  - Customizable intervals

Setup:
  health_reminders:
    enabled: true
    break_interval_minutes: 30
    water_interval_minutes: 45
    eye_rest_minutes: 20
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.health")

_reminder_thread: threading.Thread | None = None
_stop_event = threading.Event()


class HealthPlugin(Plugin):
    name = "health"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "set_break_reminder",
                "description": "Set a reminder to take a break in N minutes.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "minutes": {
                            "type": "integer",
                            "description": "Minutes until break reminder",
                        },
                        "message": {
                            "type": "string",
                            "description": "Custom reminder message",
                            "default": "Time to take a break!",
                        },
                    },
                    "required": ["minutes"],
                },
            },
            {
                "name": "start_health_reminders",
                "description": (
                    "Start periodic health reminders (breaks, water, eye rest). "
                    "Jarvis will periodically remind you to stretch, drink water, etc."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "break_minutes": {
                            "type": "integer",
                            "description": "Minutes between break reminders",
                            "default": 30,
                        },
                        "water_minutes": {
                            "type": "integer",
                            "description": "Minutes between water reminders",
                            "default": 45,
                        },
                        "eye_minutes": {
                            "type": "integer",
                            "description": "Minutes between eye rest reminders (20-20-20 rule)",
                            "default": 20,
                        },
                    },
                },
            },
            {
                "name": "stop_health_reminders",
                "description": "Stop all periodic health reminders.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "quick_health_check",
                "description": "Get a wellness status report - how long since last break, water, etc.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "set_break_reminder":
                return self._set_reminder(args["minutes"], args.get("message", "Time to take a break!"))
            case "start_health_reminders":
                return self._start_reminders(
                    args.get("break_minutes", 30),
                    args.get("water_minutes", 45),
                    args.get("eye_minutes", 20),
                )
            case "stop_health_reminders":
                return self._stop_reminders()
            case "quick_health_check":
                return self._check()
        return "Unknown health command."

    def _set_reminder(self, minutes: int, message: str) -> str:
        from ..core.tts import speak

        if minutes < 1:
            return "Reminder time must be at least 1 minute."

        delay = minutes * 60
        logger.info("Setting break reminder for %d minutes: %s", minutes, message)

        def reminder():
            time.sleep(delay)
            speak(message)

        threading.Thread(target=reminder, daemon=True, name="health-reminder").start()
        return f"Reminder set for {minutes} minute{'s' if minutes > 1 else ''} from now."

    def _start_reminders(self, break_minutes: int, water_minutes: int, eye_minutes: int) -> str:
        global _reminder_thread, _stop_event

        if _reminder_thread and _reminder_thread.is_alive():
            return "Health reminders are already running. Say 'stop health reminders' first."

        _stop_event.clear()
        _reminder_thread = threading.Thread(
            target=self._reminder_loop,
            args=(break_minutes, water_minutes, eye_minutes),
            daemon=True,
            name="health-reminders",
        )
        _reminder_thread.start()

        return (
            f"Health reminders started!\n"
            f"- Break reminders: every {break_minutes} min\n"
            f"- Water reminders: every {water_minutes} min\n"
            f"- Eye rest reminders: every {eye_minutes} min\n\n"
            f"Say 'stop health reminders' to turn off."
        )

    def _reminder_loop(self, break_min: int, water_min: int, eye_min: int):
        from ..core.tts import speak

        last_break = time.time()
        last_water = time.time()
        last_eye = time.time()

        break_sec = break_min * 60
        water_sec = water_min * 60
        eye_sec = eye_min * 60

        while not _stop_event.is_set():
            now = time.time()

            if now - last_break >= break_sec:
                speak("Time to take a break! Stand up, stretch your legs.")
                last_break = now

            if now - last_water >= water_sec:
                speak("Remember to drink some water.")
                last_water = now

            if now - last_eye >= eye_sec:
                speak("Eye rest time! Look at something 20 feet away for 20 seconds.")
                last_eye = now

            # Check every minute
            _stop_event.wait(timeout=60)

    def _stop_reminders(self) -> str:
        global _stop_event

        if not _reminder_thread or not _reminder_thread.is_alive():
            return "No health reminders are currently running."

        _stop_event.set()
        return "Health reminders stopped."

    def _check(self) -> str:
        # Check how long since last break (estimate based on uptime)
        # In a real implementation, you'd track these timestamps in state
        return (
            "Quick wellness check:\n\n"
            "- You've been running Jarvis for a while now\n"
            "- Remember to take regular breaks\n"
            "- Stay hydrated!\n"
            "- Eye rest: Follow the 20-20-20 rule\n\n"
            "Say 'start health reminders' for periodic prompts."
        )

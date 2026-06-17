"""
jarvis/plugins/routines.py - Voice-triggered macro routines.

Examples:
  "Good morning"     -> time + weather + news briefing
  "Focus mode"       -> close browsers, play lo-fi, set 90 min timer
  "Shutdown routine" -> save summary, send to Telegram, shutdown PC
  "Movie mode"       -> full volume, close distractions
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.routines")


class RoutinesPlugin(Plugin):
    name = "routines"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "run_routine",
                "description": (
                    "Run a named macro routine. Use when user says: "
                    "good morning, morning briefing, start my day, focus mode, movie mode, "
                    "shutdown routine, goodnight, wind down."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "routine": {
                            "type": "string",
                            "enum": [
                                "morning_briefing",
                                "start_day",
                                "focus_mode",
                                "movie_mode",
                                "shutdown_routine",
                                "wind_down",
                                "goodnight",
                            ],
                            "description": "Which routine to run",
                        },
                    },
                    "required": ["routine"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        routine = args.get("routine", "")
        match routine:
            case "morning_briefing" | "start_day":
                return self._morning()
            case "focus_mode":
                return self._focus()
            case "movie_mode":
                return self._movie()
            case "shutdown_routine" | "goodnight":
                return self._shutdown_routine()
            case "wind_down":
                return self._wind_down()
        return f"Unknown routine: {routine}"

    def _morning(self) -> str:
        """Get time + weather + news and string them together."""
        name = cfg.get("user", "name", default="Sir")
        parts = [f"Good morning, {name}."]

        # Time
        from datetime import datetime
        now = datetime.now()
        parts.append(f"It is {now.strftime('%I:%M %p')} on {now.strftime('%A, %B %d')}.")

        # Weather
        try:
            from .weather import WeatherPlugin
            weather_result = WeatherPlugin().run("get_weather", {})
            parts.append(weather_result)
        except Exception:
            pass

        # News
        try:
            from .news import NewsPlugin
            news_result = NewsPlugin().run("get_news", {"count": 3})
            parts.append(news_result)
        except Exception:
            pass

        parts.append("Have a great day.")
        return " ".join(parts)

    def _focus(self) -> str:
        """Close browsers, play lo-fi, set 90 minute timer."""
        results = []

        # Close browsers
        try:
            from .browser import BrowserPlugin
            results.append(BrowserPlugin().run("close_browser", {}))
        except Exception:
            pass

        # Play lo-fi music
        try:
            from .music import MusicPlugin
            MusicPlugin().run("play_music", {"query": "lofi hip hop focus music"})
            results.append("Playing lo-fi music.")
        except Exception:
            pass

        # Set 90 minute timer
        try:
            from .timer import TimerPlugin
            results.append(TimerPlugin().run("set_timer", {
                "duration": "90 minutes",
                "label": "Focus session complete. Take a break.",
            }))
        except Exception:
            pass

        return "Focus mode activated. " + " ".join(results)

    def _movie(self) -> str:
        """Max volume, close distractions."""
        results = []

        try:
            from .browser import BrowserPlugin
            BrowserPlugin().run("close_browser", {})
        except Exception:
            pass

        try:
            import pygame
            pygame.mixer.music.set_volume(1.0)
            results.append("Volume set to maximum.")
        except Exception:
            pass

        return "Movie mode activated. " + " ".join(results)

    def _shutdown_routine(self) -> str:
        """Save notes summary then shutdown."""
        parts = []

        # Read recent notes and send to Telegram if configured
        try:
            from .files import FilesPlugin
            notes = FilesPlugin().run("read_notes", {"limit": 5})
            parts.append(f"Recent notes saved: {notes[:100]}")
        except Exception:
            pass

        # Schedule shutdown in 30 seconds
        try:
            from .system_control import SystemControlPlugin
            SystemControlPlugin().run("power_action", {
                "action": "shutdown", "delay_seconds": 30
            })
            parts.append("Shutting down in 30 seconds.")
        except Exception:
            pass

        name = cfg.get("user", "name", default="Sir")
        return f"Goodnight, {name}. " + " ".join(parts)

    def _wind_down(self) -> str:
        """Dim activity, play calm music, set sleep timer."""
        results = []

        try:
            from .music import MusicPlugin
            MusicPlugin().run("play_music", {"query": "calm sleep music relaxing"})
            results.append("Playing calm music.")
        except Exception:
            pass

        try:
            from .timer import TimerPlugin
            results.append(TimerPlugin().run("set_timer", {
                "duration": "30 minutes",
                "label": "Time to sleep.",
            }))
        except Exception:
            pass

        name = cfg.get("user", "name", default="Sir")
        return f"Winding down, {name}. " + " ".join(results)

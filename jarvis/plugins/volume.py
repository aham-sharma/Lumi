"""
jarvis/plugins/volume.py - System volume control via amixer.

Voice: "volume up", "volume down", "set volume to 70", "mute"
Response: "Volume set to 70 percent."
"""
from __future__ import annotations

import logging
import subprocess

from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.volume")

_DEFAULT_VOLUME = int(cfg.get("audio", "default_volume", default=70))
_STEP = int(cfg.get("music", "volume_step", default=10) * 100)  # convert 0.1 → 10


def _run_amixer(args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["amixer", "sset", "PCM"] + args,
            capture_output=True, text=True, timeout=5,
        )
        return result.stdout.strip()
    except FileNotFoundError:
        return "amixer not found"
    except Exception as e:
        return str(e)


def _get_volume() -> int | None:
    try:
        result = subprocess.run(["amixer", "sget", "PCM"], capture_output=True, text=True, timeout=5)
        import re
        m = re.search(r"\[(\d+)%\]", result.stdout)
        return int(m.group(1)) if m else None
    except Exception:
        return None


class VolumePlugin(Plugin):
    name = "volume"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "set_volume",
                "description": (
                    "Set system volume. Use when user says 'volume up', 'volume down', "
                    "'set volume to X', 'mute', or 'unmute'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "level": {
                            "type": "integer",
                            "description": "Volume level 0-100. Use -1 for 'up' (+10%), -2 for 'down' (-10%), -3 for mute.",
                        }
                    },
                    "required": ["level"],
                },
            }
        ]

    def run(self, tool_name: str, args: dict) -> str:
        if tool_name != "set_volume":
            return f"Unknown tool: {tool_name}"

        level = int(args.get("level", _DEFAULT_VOLUME))

        if level == -3:
            _run_amixer(["mute"])
            return "Muted."

        if level == -1:
            current = _get_volume()
            level = min(100, (current or 50) + 10)
        elif level == -2:
            current = _get_volume()
            level = max(0, (current or 50) - 10)

        level = max(0, min(100, level))
        _run_amixer([f"{level}%", "unmute"])
        logger.info("Volume set to %d%%", level)
        return f"Volume set to {level} percent."

    def startup(self):
        _run_amixer([f"{_DEFAULT_VOLUME}%", "unmute"])
        logger.info("Volume initialised to %d%%", _DEFAULT_VOLUME)

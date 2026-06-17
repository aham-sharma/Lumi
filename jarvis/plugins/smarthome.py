"""
jarvis/plugins/smarthome.py - Philips Hue with full multi-room group control.

Setup:
  1. pip install phue
  2. Make sure your PC and Hue Bridge are on the same WiFi
  3. Add to .env:
       HUE_BRIDGE_IP=192.168.x.x   (find at https://discovery.meethue.com)
  4. First run: press the button on your Hue Bridge when Jarvis asks,
     username saved automatically to ~/.jarvis/hue_username.txt

Room names come directly from your Hue app - use the same names you set there.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.smarthome")

_USERNAME_PATH = Path.home() / ".jarvis" / "hue_username.txt"

COLOR_MAP = {
    "red":        (0,     254),
    "orange":     (5000,  254),
    "yellow":     (10000, 254),
    "green":      (25500, 254),
    "blue":       (46920, 254),
    "purple":     (50000, 254),
    "pink":       (56100, 254),
    "warm white": (8000,  120),
    "cool white": (34000,  50),
    "white":      (34000,  50),
    "daylight":   (40000,  50),
}

SCENE_MAP = {
    "movie":       (0,     50,  40,  True),
    "reading":     (34000, 50,  254, True),
    "sunrise":     (8000,  200, 150, True),
    "relax":       (8000,  150, 100, True),
    "energize":    (40000, 100, 254, True),
    "concentrate": (40000,  80, 220, True),
    "nightlight":  (8000,  254, 10,  True),
}


# FIX: Cache the bridge connection at module level so we don't reconnect on every command
_bridge_cache: dict = {"instance": None, "ip": None, "username": None}
_bridge_lock = threading.Lock()


def _get_bridge():
    """Return a cached Bridge instance, reconnecting only if needed."""
    try:
        from phue import Bridge
        ip = os.getenv("HUE_BRIDGE_IP", "")
        if not ip:
            return None, (
                "HUE_BRIDGE_IP not set in .env. "
                "Find your bridge IP at https://discovery.meethue.com"
            )

        with _bridge_lock:
            username = _USERNAME_PATH.read_text().strip() if _USERNAME_PATH.exists() else None

            # FIX: Reuse existing bridge if IP and username haven't changed
            cached = _bridge_cache["instance"]
            if (
                cached is not None
                and _bridge_cache["ip"] == ip
                and _bridge_cache["username"] == username
            ):
                return cached, None

            # Create a new bridge connection
            if username:
                b = Bridge(ip, username=username)
            else:
                b = Bridge(ip)
                try:
                    b.connect()
                    _USERNAME_PATH.parent.mkdir(parents=True, exist_ok=True)
                    _USERNAME_PATH.write_text(b.username)
                    username = b.username
                except Exception:
                    return None, (
                        "Please press the round button on top of your Philips Hue Bridge "
                        "then say the command again within 30 seconds."
                    )

            _bridge_cache["instance"] = b
            _bridge_cache["ip"] = ip
            _bridge_cache["username"] = username
            return b, None

    except ImportError:
        return None, "phue not installed. Run: pip install phue"
    except Exception as e:
        return None, f"Hue bridge error: {e}"


class SmartHomePlugin(Plugin):
    name = "smarthome"

    # FIX: Move thread state to instance variables (not class variables) to avoid
    # shared state across multiple plugin instances causing race conditions
    def __init__(self):
        self._party_thread: threading.Thread | None = None
        self._party_stop = threading.Event()  # FIX: instance-level, not class-level

    def tools(self) -> list[dict]:
        return [
            {
                "name": "control_lights",
                "description": (
                    "Control Philips Hue smart lights by room or individually. "
                    "Use when user says: turn on/off lights, dim, brighten, "
                    "set a room to a percentage, change color, activate a scene, "
                    "movie mode, reading mode, party mode, list rooms, what rooms are on."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["on", "off", "brightness", "color", "scene",
                                     "status", "list_rooms", "party"],
                            "description": "Action to perform",
                        },
                        "room": {
                            "type": "string",
                            "description": (
                                "Room name matching your Hue app e.g. bedroom, living room, kitchen. "
                                "Leave empty to target ALL rooms at once."
                            ),
                        },
                        "brightness": {
                            "type": "integer",
                            "description": "Brightness 0-100 percent",
                        },
                        "color": {
                            "type": "string",
                            "description": "Color: red, orange, yellow, green, blue, purple, pink, warm white, cool white, daylight",
                        },
                        "scene": {
                            "type": "string",
                            "enum": ["movie", "reading", "sunrise", "relax",
                                     "energize", "concentrate", "nightlight"],
                            "description": "Preset scene name",
                        },
                    },
                    "required": ["action"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        action = args.get("action", "")

        # Party mode stop doesn't need bridge connection
        if action == "party" and self._party_thread and self._party_thread.is_alive():
            self._party_stop.set()
            return "Party mode stopped."

        bridge, error = _get_bridge()
        if error:
            return error

        room       = args.get("room", "").lower().strip()
        brightness = args.get("brightness")
        color      = args.get("color", "").lower().strip()
        scene      = args.get("scene", "").lower().strip()

        match action:
            case "on":          return self._set_power(bridge, room, on=True)
            case "off":         return self._set_power(bridge, room, on=False)
            case "brightness":  return self._set_brightness(bridge, room, brightness or 50)
            case "color":       return self._set_color(bridge, room, color)
            case "scene":       return self._set_scene(bridge, room, scene)
            case "status":      return self._get_status(bridge)
            case "list_rooms":  return self._list_rooms(bridge)
            case "party":       return self._party_mode(bridge, room)

        return "Unknown light command."

    # ── Group resolution ───────────────────────────────────────────────────────

    def _get_groups(self, bridge, room: str) -> list:
        try:
            all_groups = [g for g in bridge.groups if g.group_id != "0"]
            if not room:
                return all_groups
            matches = [g for g in all_groups if room in g.name.lower()]
            if matches:
                return matches
            return [l for l in bridge.lights if room in l.name.lower()]
        except Exception:
            lights = bridge.lights
            if not room:
                return lights
            return [l for l in lights if room in l.name.lower()]

    def _apply(self, bridge, group, settings: dict):
        try:
            if hasattr(group, "group_id"):
                bridge.set_group(group.group_id, settings)
            else:
                bridge.set_light(group.light_id, settings)
        except Exception as e:
            logger.warning("Could not apply to %s: %s", group.name, e)

    # ── Actions ────────────────────────────────────────────────────────────────

    def _set_power(self, bridge, room: str, on: bool) -> str:
        groups = self._get_groups(bridge, room)
        if not groups:
            return f"No room or light found matching '{room}'."
        for g in groups:
            self._apply(bridge, g, {"on": on})
        return f"Turned {'on' if on else 'off'} {room or 'all lights'}."

    def _set_brightness(self, bridge, room: str, percent: int) -> str:
        groups = self._get_groups(bridge, room)
        if not groups:
            return f"No room or light found matching '{room}'."
        bri = int(min(254, max(1, percent * 254 / 100)))
        for g in groups:
            self._apply(bridge, g, {"on": True, "bri": bri})
        return f"Set {room or 'all lights'} to {percent} percent brightness."

    def _set_color(self, bridge, room: str, color: str) -> str:
        hue_sat = COLOR_MAP.get(color)
        if not hue_sat:
            return f"Unknown color '{color}'. Try: {', '.join(COLOR_MAP.keys())}."
        groups = self._get_groups(bridge, room)
        if not groups:
            return f"No room or light found matching '{room}'."
        hue, sat = hue_sat
        for g in groups:
            self._apply(bridge, g, {"on": True, "hue": hue, "sat": sat, "bri": 200})
        return f"Set {room or 'all lights'} to {color}."

    def _set_scene(self, bridge, room: str, scene: str) -> str:
        params = SCENE_MAP.get(scene)
        if not params:
            return f"Unknown scene '{scene}'."
        hue, sat, bri, set_bri = params
        groups = self._get_groups(bridge, room)
        if not groups:
            return f"No room or light found matching '{room}'."
        settings: dict = {"on": True, "hue": hue, "sat": sat}
        if set_bri:
            settings["bri"] = bri
        for g in groups:
            self._apply(bridge, g, settings)
        return f"{scene.title()} mode activated for {room or 'all lights'}."

    def _party_mode(self, bridge, room: str) -> str:
        colors = list(COLOR_MAP.items())
        groups = self._get_groups(bridge, room)
        if not groups:
            return "No lights found for party mode."

        self._party_stop.clear()

        def _cycle():
            i = 0
            while not self._party_stop.is_set():
                for j, g in enumerate(groups):
                    _, (hue, sat) = colors[(i + j) % len(colors)]
                    try:
                        self._apply(bridge, g, {"on": True, "hue": hue, "sat": sat, "bri": 200})
                    except Exception:
                        pass
                i += 1
                time.sleep(1.5)

        self._party_thread = threading.Thread(target=_cycle, daemon=True, name="hue-party")
        self._party_thread.start()
        return "Party mode activated. Say party mode again to stop."

    # ── Status ─────────────────────────────────────────────────────────────────

    def _get_status(self, bridge) -> str:
        try:
            groups = [g for g in bridge.groups if g.group_id != "0"]
            if groups:
                on_rooms  = [g.name for g in groups if g.action.get("on", False)]
                off_rooms = [g.name for g in groups if not g.action.get("on", False)]
                parts = []
                if on_rooms:  parts.append(f"Rooms on: {', '.join(on_rooms)}")
                if off_rooms: parts.append(f"Rooms off: {', '.join(off_rooms)}")
                return ". ".join(parts) if parts else "No rooms found."
            lights     = bridge.lights
            on_lights  = [l.name for l in lights if l.on]
            off_lights = [l.name for l in lights if not l.on]
            parts = []
            if on_lights:  parts.append(f"On: {', '.join(on_lights)}")
            if off_lights: parts.append(f"Off: {', '.join(off_lights)}")
            return ". ".join(parts) if parts else "No lights found."
        except Exception as e:
            return f"Could not get status: {e}"

    def _list_rooms(self, bridge) -> str:
        try:
            groups = [g for g in bridge.groups if g.group_id != "0"]
            if groups:
                return "Your Hue rooms: " + ", ".join(g.name for g in groups)
            lights = bridge.lights
            return "Individual lights: " + ", ".join(l.name for l in lights)
        except Exception as e:
            return f"Could not list rooms: {e}"

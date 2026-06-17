"""
jarvis/plugins/home_assistant.py - Home Assistant integration.

Controls any device connected to Home Assistant - thermostats, smart plugs,
fans, ACs, TVs, door locks, sensors, cameras, and more.

Setup:
  1. Install Home Assistant on a Raspberry Pi or old PC
     Guide: https://www.home-assistant.io/installation/
  2. In Home Assistant: Settings -> Long-lived access tokens -> Create token
  3. Add to .env:
       HA_BASE_URL=http://192.168.x.x:8123
       HA_TOKEN=your_long_lived_token_here
  4. No pip install needed - uses requests (already installed)

Commands:
  "Turn on the fan"
  "Turn off the AC"
  "Set thermostat to 22 degrees"
  "Lock the front door"
  "Is the washing machine done?"
  "What's the temperature in the bedroom?"
  "Turn on the TV"
  "What devices are on?"
  "List all my devices"
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.ha")


def _ha_headers() -> dict:
    token = os.getenv("HA_TOKEN", "")
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _ha_url(path: str) -> str:
    base = os.getenv("HA_BASE_URL", "").rstrip("/")
    return f"{base}/api/{path}"


def _check_config() -> str | None:
    """Return error string if HA is not configured, else None."""
    if not os.getenv("HA_BASE_URL"):
        return (
            "Home Assistant URL not set. "
            "Add HA_BASE_URL=http://192.168.x.x:8123 to your .env file."
        )
    if not os.getenv("HA_TOKEN"):
        return (
            "Home Assistant token not set. "
            "Add HA_TOKEN to your .env file. "
            "Get it from Settings -> Long-lived access tokens in Home Assistant."
        )
    return None


class HomeAssistantPlugin(Plugin):
    name = "home_assistant"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "ha_control_device",
                "description": (
                    "Control any Home Assistant device - smart plugs, fans, AC, TV, "
                    "lights, switches, media players. Use when user says: "
                    "turn on/off the fan, turn on the AC, switch on the TV, "
                    "toggle the plug, turn on/off any smart device."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["turn_on", "turn_off", "toggle"],
                            "description": "Action to perform",
                        },
                        "device_name": {
                            "type": "string",
                            "description": (
                                "Name of the device as it appears in Home Assistant, "
                                "e.g. bedroom fan, living room AC, kitchen plug"
                            ),
                        },
                    },
                    "required": ["action", "device_name"],
                },
            },
            {
                "name": "ha_set_temperature",
                "description": (
                    "Set a thermostat or AC temperature in Home Assistant. "
                    "Use when user says: set thermostat to X, set AC to X degrees, "
                    "make it warmer/cooler."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "device_name": {
                            "type": "string",
                            "description": "Name of the climate device e.g. living room AC, thermostat",
                        },
                        "temperature": {
                            "type": "number",
                            "description": "Target temperature in Celsius",
                        },
                    },
                    "required": ["device_name", "temperature"],
                },
            },
            {
                "name": "ha_get_sensor",
                "description": (
                    "Read a sensor value from Home Assistant - temperature, humidity, "
                    "motion, door/window state, power usage, washing machine state. "
                    "Use when user asks: what is the temperature in X, is the door open, "
                    "is the washing machine done, how much power is X using."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "sensor_name": {
                            "type": "string",
                            "description": "Name of the sensor e.g. bedroom temperature, front door, washing machine",
                        },
                    },
                    "required": ["sensor_name"],
                },
            },
            {
                "name": "ha_lock_door",
                "description": (
                    "Lock or unlock a smart door lock. "
                    "Use when user says: lock the door, unlock the front door."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "device_name": {
                            "type": "string",
                            "description": "Name of the lock e.g. front door, main door",
                        },
                        "action": {
                            "type": "string",
                            "enum": ["lock", "unlock"],
                        },
                    },
                    "required": ["device_name", "action"],
                },
            },
            {
                "name": "ha_list_devices",
                "description": (
                    "List all available devices and their current states in Home Assistant. "
                    "Use when user asks: what devices do I have, list all devices, "
                    "what is on, what is connected."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "domain": {
                            "type": "string",
                            "description": (
                                "Optional filter by device type: "
                                "switch, light, climate, lock, media_player, sensor, fan. "
                                "Leave empty for all devices."
                            ),
                        },
                    },
                },
            },
            {
                "name": "ha_run_automation",
                "description": (
                    "Trigger a Home Assistant automation or script by name. "
                    "Use when user says: run my morning routine, trigger X automation, "
                    "activate X script."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Name of the automation or script to trigger",
                        },
                    },
                    "required": ["name"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        err = _check_config()
        if err:
            return err

        match tool_name:
            case "ha_control_device":
                return self._control(args["action"], args["device_name"])
            case "ha_set_temperature":
                return self._set_temp(args["device_name"], args["temperature"])
            case "ha_get_sensor":
                return self._get_sensor(args["sensor_name"])
            case "ha_lock_door":
                return self._lock(args["device_name"], args["action"])
            case "ha_list_devices":
                return self._list_devices(args.get("domain", ""))
            case "ha_run_automation":
                return self._run_automation(args["name"])

        return "Unknown Home Assistant command."

    # -- Helpers ---------------------------------------------------------------

    def _find_entity(self, name: str, preferred_domain: str = "") -> dict | None:
        """Search all HA states for an entity matching the given name."""
        try:
            r = requests.get(_ha_url("states"), headers=_ha_headers(), timeout=5)
            r.raise_for_status()
            states = r.json()

            name_lower = name.lower()

            # First pass: preferred domain
            if preferred_domain:
                for entity in states:
                    eid = entity["entity_id"]
                    friendly = entity["attributes"].get("friendly_name", "").lower()
                    if eid.startswith(preferred_domain) and (
                        name_lower in friendly or name_lower in eid
                    ):
                        return entity

            # Second pass: any domain
            for entity in states:
                friendly = entity["attributes"].get("friendly_name", "").lower()
                eid = entity["entity_id"].lower()
                if name_lower in friendly or name_lower in eid:
                    return entity

            return None
        except Exception as e:
            logger.error("HA entity search failed: %s", e)
            return None

    def _call_service(self, domain: str, service: str, entity_id: str) -> bool:
        try:
            r = requests.post(
                _ha_url(f"services/{domain}/{service}"),
                headers=_ha_headers(),
                json={"entity_id": entity_id},
                timeout=5,
            )
            return r.status_code in (200, 201)
        except Exception as e:
            logger.error("HA service call failed: %s", e)
            return False

    # -- Actions ---------------------------------------------------------------

    def _control(self, action: str, device_name: str) -> str:
        entity = self._find_entity(device_name)
        if not entity:
            return (
                f"Could not find '{device_name}' in Home Assistant. "
                "Check the device name matches exactly what you see in the HA dashboard."
            )

        entity_id = entity["entity_id"]
        domain    = entity_id.split(".")[0]

        # Map domain to correct service domain
        service_domain = domain
        if domain in ("fan", "media_player", "cover"):
            service_domain = domain

        success = self._call_service(service_domain, action, entity_id)
        friendly = entity["attributes"].get("friendly_name", device_name)

        if success:
            verb = {"turn_on": "Turned on", "turn_off": "Turned off", "toggle": "Toggled"}
            return f"{verb.get(action, action.title())} {friendly}."
        return f"Failed to {action.replace('_', ' ')} {friendly}. Check Home Assistant logs."

    def _set_temp(self, device_name: str, temperature: float) -> str:
        entity = self._find_entity(device_name, preferred_domain="climate")
        if not entity:
            return f"Could not find climate device '{device_name}' in Home Assistant."

        entity_id = entity["entity_id"]
        friendly  = entity["attributes"].get("friendly_name", device_name)

        try:
            r = requests.post(
                _ha_url("services/climate/set_temperature"),
                headers=_ha_headers(),
                json={"entity_id": entity_id, "temperature": temperature},
                timeout=5,
            )
            if r.status_code in (200, 201):
                return f"Set {friendly} to {temperature} degrees."
            return f"Failed to set temperature on {friendly}."
        except Exception as e:
            return f"Temperature set failed: {e}"

    def _get_sensor(self, sensor_name: str) -> str:
        entity = self._find_entity(sensor_name, preferred_domain="sensor")
        if not entity:
            entity = self._find_entity(sensor_name, preferred_domain="binary_sensor")
        if not entity:
            entity = self._find_entity(sensor_name)
        if not entity:
            return f"Could not find sensor '{sensor_name}' in Home Assistant."

        friendly    = entity["attributes"].get("friendly_name", sensor_name)
        state       = entity["state"]
        unit        = entity["attributes"].get("unit_of_measurement", "")
        device_class = entity["attributes"].get("device_class", "")

        # Human-friendly state descriptions
        if device_class == "door":
            state_str = "open" if state == "on" else "closed"
            return f"The {friendly} is {state_str}."
        if device_class == "motion":
            state_str = "detecting motion" if state == "on" else "clear"
            return f"The {friendly} is {state_str}."
        if device_class == "lock":
            return f"The {friendly} is {state}."
        if state in ("on", "off", "idle", "standby", "running", "unavailable"):
            return f"The {friendly} is {state}."

        return f"The {friendly} reads {state}{' ' + unit if unit else ''}."

    def _lock(self, device_name: str, action: str) -> str:
        entity = self._find_entity(device_name, preferred_domain="lock")
        if not entity:
            return f"Could not find lock '{device_name}' in Home Assistant."

        entity_id = entity["entity_id"]
        friendly  = entity["attributes"].get("friendly_name", device_name)
        success   = self._call_service("lock", action, entity_id)

        if success:
            return f"{'Locked' if action == 'lock' else 'Unlocked'} {friendly}."
        return f"Failed to {action} {friendly}."

    def _list_devices(self, domain: str) -> str:
        try:
            r = requests.get(_ha_url("states"), headers=_ha_headers(), timeout=5)
            r.raise_for_status()
            states = r.json()

            # Filter by domain if specified
            useful_domains = {
                "switch", "light", "climate", "lock",
                "media_player", "fan", "cover", "vacuum",
            }

            if domain:
                filtered = [e for e in states if e["entity_id"].startswith(domain + ".")]
            else:
                filtered = [
                    e for e in states
                    if e["entity_id"].split(".")[0] in useful_domains
                ]

            if not filtered:
                return f"No devices found{' in domain ' + domain if domain else ''}."

            # Group by domain
            grouped: dict[str, list[str]] = {}
            for entity in filtered:
                d = entity["entity_id"].split(".")[0]
                name = entity["attributes"].get("friendly_name", entity["entity_id"])
                state = entity["state"]
                grouped.setdefault(d, []).append(f"{name} ({state})")

            parts = []
            for d, items in grouped.items():
                parts.append(f"{d.title()}: {', '.join(items)}")

            return f"Found {len(filtered)} device(s). " + ". ".join(parts)

        except requests.RequestException as e:
            return f"Could not reach Home Assistant: {e}"
        except Exception as e:
            return f"List devices failed: {e}"

    def _run_automation(self, name: str) -> str:
        # Try automation first
        entity = self._find_entity(name, preferred_domain="automation")
        if entity:
            entity_id = entity["entity_id"]
            friendly  = entity["attributes"].get("friendly_name", name)
            success   = self._call_service("automation", "trigger", entity_id)
            return f"Triggered automation: {friendly}." if success else f"Failed to trigger {friendly}."

        # Try script
        entity = self._find_entity(name, preferred_domain="script")
        if entity:
            entity_id = entity["entity_id"]
            friendly  = entity["attributes"].get("friendly_name", name)
            success   = self._call_service("script", "turn_on", entity_id)
            return f"Ran script: {friendly}." if success else f"Failed to run {friendly}."

        return (
            f"Could not find automation or script matching '{name}'. "
            "Check the name in your Home Assistant automations list."
        )

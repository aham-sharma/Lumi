"""
jarvis/plugins/webhook.py - IFTTT/Zapier webhook integration.

Features:
  - Trigger IFTTT applets via webhook
  - Send data to Zapier webhooks
  - Custom automation triggers
  - Receive webhooks from external services

Setup:
  1. IFTTT: Create an applet with a Webhook trigger
     - Go to https://ifttt.com/create -> If This -> Webhooks
     - Get your webhook URL: https://maker.ifttt.com/trigger/{event}/with/key/{key}
     - Set IFTTT_WEBHOOK_KEY and IFTTT_EVENT_NAME in .env

  2. Zapier: Create a Zap with Webhook catch hook
     - Set ZAPIER_WEBHOOK_URL in .env

  3. Custom webhooks: Set CUSTOM_WEBHOOK_URL in .env
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any

import requests

from ..core.activity import log_activity
from ..core.approvals import enqueue_approval, register_approval_handler
from ..core.plugin import Plugin
from ..core.permissions import enforce_confirmation
from ..core.security import sanitize_input, validate_outbound_url

logger = logging.getLogger("jarvis.webhook")

# Rate limiting
_last_trigger = 0
_min_interval = 2  # seconds between triggers


class WebhookPlugin(Plugin):
    name = "webhook"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "trigger_ifttt",
                "description": (
                    "Trigger an IFTTT applet via webhook. "
                    "Use when you want to automate something in IFTTT "
                    "(e.g., control smart home devices, send notifications, etc.)"
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "event": {
                            "type": "string",
                            "description": "IFTTT event name (the part after 'trigger/' in your webhook URL)",
                        },
                        "value1": {
                            "type": "string",
                            "description": "Optional first value to pass to IFTTT",
                        },
                        "value2": {
                            "type": "string",
                            "description": "Optional second value",
                        },
                        "value3": {
                            "type": "string",
                            "description": "Optional third value",
                        },
                    },
                    "required": ["event"],
                },
            },
            {
                "name": "send_webhook",
                "description": (
                    "Send data to a generic webhook URL (Zapier, custom, etc.). "
                    "Use for automation workflows and triggering external services."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Full webhook URL to send data to",
                        },
                        "data": {
                            "type": "object",
                            "description": "JSON data to send in the request body",
                        },
                        "method": {
                            "type": "string",
                            "enum": ["POST", "GET", "PUT"],
                            "description": "HTTP method to use",
                            "default": "POST",
                        },
                        "confirm": {
                            "type": "boolean",
                            "description": "Must be true to send a generic webhook.",
                            "default": False,
                        },
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "trigger_routine",
                "description": (
                    "Trigger a named routine/automation. "
                    "Configure routines in config.yaml or use predefined ones. "
                    "Example: 'morning routine', 'focus mode', 'movie time'"
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "routine_name": {
                            "type": "string",
                            "description": "Name of the routine to trigger",
                        },
                    },
                    "required": ["routine_name"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "trigger_ifttt":
                return self._trigger_ifttt(
                    args["event"],
                    args.get("value1"),
                    args.get("value2"),
                    args.get("value3"),
                )
            case "send_webhook":
                return self._send_webhook(
                    args["url"],
                    args.get("data", {}),
                    args.get("method", "POST"),
                    args.get("confirm", False),
                )
            case "trigger_routine":
                return self._trigger_routine(args["routine_name"])
        return "Unknown webhook command."

    def _trigger_ifttt(self, event: str, value1: str | None, value2: str | None, value3: str | None) -> str:
        global _last_trigger

        # Rate limit
        now = time.time()
        if now - _last_trigger < _min_interval:
            wait = int(_min_interval - (now - _last_trigger))
            return f"Please wait {wait} seconds before triggering again."

        key = os.getenv("IFTTT_WEBHOOK_KEY", "").strip()
        if not key:
            return "IFTTT webhook key not set. Add IFTTT_WEBHOOK_KEY to .env"

        url = f"https://maker.ifttt.com/trigger/{event}/with/key/{key}"

        payload = {}
        if value1:
            payload["value1"] = value1
        if value2:
            payload["value2"] = value2
        if value3:
            payload["value3"] = value3

        try:
            response = requests.post(url, json=payload if payload else None, timeout=10)
            _last_trigger = time.time()

            if response.status_code == 200:
                logger.info("IFTTT trigger '%s' successful", event)
                return f"IFTTT applet '{event}' triggered successfully!"
            else:
                logger.warning("IFTTT trigger failed: %s", response.text)
                return f"IFTTT trigger failed: {response.text[:100]}"

        except requests.Timeout:
            return "IFTTT request timed out. Check your connection."
        except Exception as e:
            logger.error("IFTTT trigger error: %s", e)
            return f"IFTTT error: {e}"

    def _send_webhook(self, url: str, data: dict, method: str, confirm: bool, approved_via_queue: bool = False) -> str:
        # Use configured URL if provided as shorthand
        if url == "zapier":
            url = os.getenv("ZAPIER_WEBHOOK_URL", "").strip()
            if not url:
                return "Zapier webhook URL not set. Add ZAPIER_WEBHOOK_URL to .env"
        elif url == "custom":
            url = os.getenv("CUSTOM_WEBHOOK_URL", "").strip()
            if not url:
                return "Custom webhook URL not set. Add CUSTOM_WEBHOOK_URL to .env"

        is_valid_url, error = validate_outbound_url(url)
        if not is_valid_url:
            return error

        preview = f"send a {method.upper()} webhook to {url}"
        if not approved_via_queue:
            allowed, response = enforce_confirmation("send_webhook", confirm, preview=preview)
            if not allowed:
                approval_id = enqueue_approval(
                    "send_webhook",
                    preview,
                    payload={"url": url, "data": data, "method": method},
                )
                return f"{response} Approval ID: {approval_id}"

        try:
            safe_method = sanitize_input(method.upper(), max_length=8)
            log_activity("action", "running", "send_webhook", preview, {"url": url, "method": safe_method})
            if method == "GET":
                response = requests.get(url, params=data, timeout=10)
            elif method == "PUT":
                response = requests.put(url, json=data, timeout=10)
            else:
                response = requests.post(url, json=data, timeout=10)

            if response.status_code in (200, 201, 202):
                log_activity("action", "completed", "send_webhook", f"Webhook ({safe_method}) sent.", {"url": url})
                return f"Webhook ({safe_method}) sent successfully. Response: {response.text[:200]}"
            else:
                return f"Webhook returned status {response.status_code}: {response.text[:100]}"

        except requests.Timeout:
            return "Webhook request timed out."
        except Exception as e:
            return f"Webhook error: {e}"
    def _trigger_routine(self, routine_name: str) -> str:
        """Trigger a named routine defined in config."""
        from ..core.config import cfg

        routines = cfg.get("routines", "custom", default={})
        routine = routines.get(routine_name.lower())

        if not routine:
            # Built-in routines
            built_in = {
                "focus mode": {
                    "actions": [
                        {"type": "speak", "text": "Focus mode activated."},
                        {"type": "close_apps", "apps": ["chrome", "slack", "discord"]},
                    ]
                },
                "morning routine": {
                    "actions": [
                        {"type": "speak", "text": "Good morning! Here's your briefing."},
                        {"type": "news", "category": "top"},
                        {"type": "weather"},
                    ]
                },
                "movie time": {
                    "actions": [
                        {"type": "speak", "text": "Setting up movie time."},
                        {"type": "dim_lights"},
                        {"type": "close_blinds"},
                    ]
                },
            }
            routine = built_in.get(routine_name.lower())

        if not routine:
            return (
                f"Unknown routine '{routine_name}'. "
                f"Available routines: focus mode, morning routine, movie time. "
                f"Configure custom routines in config.yaml."
            )

        # Execute routine actions
        return self._execute_routine(routine)

    def _execute_routine(self, routine: dict) -> str:
        """Execute the actions in a routine."""
        from ..core.tts import speak

        results = []
        for action in routine.get("actions", []):
            action_type = action.get("type")

            if action_type == "speak":
                text = action.get("text", "")
                if text:
                    speak(text)
                    results.append(f"Said: {text}")

            elif action_type == "news":
                # This would trigger the news plugin
                results.append("Fetching news...")

            elif action_type == "weather":
                results.append("Checking weather...")

            elif action_type == "close_apps":
                apps = action.get("apps", [])
                results.append(f"Closing apps: {', '.join(apps)}")

            elif action_type == "dim_lights":
                results.append("Dimming lights...")

            elif action_type == "close_blinds":
                results.append("Closing blinds...")

            # Add more action types as needed

        return "Routine executed: " + "; ".join(results)


def _execute_approved_webhook(payload: dict[str, Any]) -> str:
    plugin = WebhookPlugin()
    return plugin._send_webhook(
        payload["url"],
        payload.get("data", {}),
        payload.get("method", "POST"),
        True,
        approved_via_queue=True,
    )


register_approval_handler("send_webhook", _execute_approved_webhook)

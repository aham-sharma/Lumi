"""
jarvis/plugins/discord.py - Discord integration via webhooks.

Features:
  - Send messages to Discord channels via webhooks
  - Rich embed formatting
  - Multiple server/channel support
  - Notification alerts

Setup:
  1. In Discord, go to a channel -> Edit Channel -> Integrations -> Webhooks
  2. Create new webhook, copy the URL
  3. Add DISCORD_WEBHOOK_URL to .env
  4. Optionally add DISCORD_WEBHOOK_URL_2, DISCORD_WEBHOOK_URL_3 for multiple channels

Usage:
  "send to Discord that the backup is complete"
  "post to #alerts channel on Discord"
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.discord")


class DiscordPlugin(Plugin):
    name = "discord"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "discord_message",
                "description": (
                    "Send a message to a Discord channel via webhook. "
                    "Use when user says 'send to Discord', 'post to Discord', "
                    "'notify Discord', 'message Discord channel'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "description": "Message to send to Discord",
                        },
                        "channel": {
                            "type": "string",
                            "description": "Channel identifier (default, alerts, announcements, etc.)",
                            "default": "default",
                        },
                        "username": {
                            "type": "string",
                            "description": "Override the webhook username (optional)",
                        },
                    },
                    "required": ["message"],
                },
            },
            {
                "name": "discord_embed",
                "description": (
                    "Send a rich embed message to Discord with title, description, and color. "
                    "Great for status updates, alerts, and formatted notifications."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Embed title",
                        },
                        "description": {
                            "type": "string",
                            "description": "Embed body text",
                        },
                        "color": {
                            "type": "string",
                            "description": "Color as hex (e.g. 00ff00 for green, ff0000 for red)",
                            "default": "7289da",
                        },
                        "channel": {
                            "type": "string",
                            "description": "Channel identifier",
                            "default": "default",
                        },
                    },
                    "required": ["title", "description"],
                },
            },
            {
                "name": "discord_status",
                "description": "Check if Discord webhooks are configured.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "discord_message":
                return self._send_message(
                    args["message"],
                    args.get("channel", "default"),
                    args.get("username"),
                )
            case "discord_embed":
                return self._send_embed(
                    args["title"],
                    args["description"],
                    args.get("color", "7289da"),
                    args.get("channel", "default"),
                )
            case "discord_status":
                return self._status()
        return "Unknown Discord command."

    def _get_webhook_url(self, channel: str = "default") -> tuple[str | None, str]:
        """Get webhook URL for a channel."""
        env_key = f"DISCORD_WEBHOOK_URL"
        if channel != "default":
            env_key = f"DISCORD_WEBHOOK_URL_{channel.upper()}"

        url = os.getenv(env_key, "").strip()
        if not url:
            # Fallback to default
            url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

        if not url:
            return None, f"Discord webhook not configured. Set {env_key} in .env"

        return url, ""

    def _send_message(self, message: str, channel: str, username: str | None) -> str:
        url, error = self._get_webhook_url(channel)
        if error:
            return error

        # Truncate message
        if len(message) > 2000:
            message = message[:1997] + "..."

        payload = {"content": message}
        if username:
            payload["username"] = username

        try:
            response = requests.post(url, json=payload, timeout=10)
            if response.status_code in (200, 204):
                return f"Message sent to Discord#{channel}."
            else:
                return f"Discord error: HTTP {response.status_code}"

        except requests.Timeout:
            return "Discord request timed out."
        except Exception as e:
            logger.error("Discord error: %s", e)
            return f"Discord error: {e}"

    def _send_embed(self, title: str, description: str, color: str, channel: str) -> str:
        url, error = self._get_webhook_url(channel)
        if error:
            return error

        # Convert color from hex to int
        try:
            color_int = int(color.replace("#", ""), 16)
        except ValueError:
            color_int = 0x7289DA  # Default Discord blurple

        from datetime import datetime
        embed = {
            "title": title,
            "description": description,
            "color": color_int,
            "footer": {
                "text": "Jarvis AI Assistant"
            },
            "timestamp": datetime.utcnow().isoformat(),
        }

        payload = {
            "content": "",
            "embeds": [embed],
        }

        try:
            response = requests.post(url, json=payload, timeout=10)
            if response.status_code in (200, 204):
                return f"Embed sent to Discord#{channel}."
            else:
                return f"Discord error: HTTP {response.status_code}"

        except requests.Timeout:
            return "Discord request timed out."
        except Exception as e:
            logger.error("Discord embed error: %s", e)
            return f"Discord error: {e}"

    def _status(self) -> str:
        default_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
        if default_url:
            return (
                "Discord webhook configured.\n"
                "Available channels: default"
                # Could list all configured webhooks
            )
        return "Discord not configured. Add DISCORD_WEBHOOK_URL to .env"

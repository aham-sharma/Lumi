"""
jarvis/plugins/slack.py - Slack integration.

Features:
  - Send messages to Slack channels
  - Send direct messages to users
  - Post formatted notifications
  - Search recent messages (with bot token)

Setup:
  1. Create a Slack App at https://api.slack.com/apps
  2. Add Bot Token Scopes: chat:write, channels:read, groups:read, im:read, im:write
  3. Install app to workspace and copy Bot Token
  4. Set SLACK_BOT_TOKEN in .env
  5. Set SLACK_DEFAULT_CHANNEL for posting defaults
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.slack")

HEADERS = {}


class SlackPlugin(Plugin):
    name = "slack"

    def __init__(self):
        self.token = os.getenv("SLACK_BOT_TOKEN", "").strip()
        if self.token:
            HEADERS["Authorization"] = f"Bearer {self.token}"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "slack_message",
                "description": (
                    "Send a message to a Slack channel or user. "
                    "Use when user says 'send to slack', 'post to slack', "
                    "'message slack channel', 'notify slack'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "channel": {
                            "type": "string",
                            "description": "Channel name (e.g. general) or ID, or @username for DM",
                        },
                        "message": {
                            "type": "string",
                            "description": "Message to send",
                        },
                        "as_user": {
                            "type": "boolean",
                            "description": "Post as the bot user instead of webhook",
                            "default": True,
                        },
                    },
                    "required": ["channel", "message"],
                },
            },
            {
                "name": "slack_list_channels",
                "description": "List available Slack channels the bot can post to.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "slack_status",
                "description": "Check if Slack integration is configured and working.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if not self.token:
            return "Slack not configured. Add SLACK_BOT_TOKEN to .env. Create a Slack App at https://api.slack.com/apps"

        match tool_name:
            case "slack_message":
                return self._send_message(
                    args["channel"],
                    args["message"],
                    args.get("as_user", True),
                )
            case "slack_list_channels":
                return self._list_channels()
            case "slack_status":
                return self._status()
        return "Unknown slack command."

    def _send_message(self, channel: str, message: str, as_user: bool = True) -> str:
        # Resolve channel name to ID if needed
        channel_id = self._resolve_channel(channel)
        if not channel_id:
            return f"Could not find channel: {channel}"

        # Format message (truncate if needed)
        if len(message) > 4000:
            message = message[:4000] + "..."

        payload = {
            "channel": channel_id,
            "text": message,
        }

        if as_user:
            payload["as_user"] = True

        try:
            response = requests.post(
                "https://slack.com/api/chat.postMessage",
                headers=HEADERS,
                json=payload,
                timeout=10,
            )
            data = response.json()

            if data.get("ok"):
                return f"Message sent to {channel}."
            else:
                return f"Slack error: {data.get('error', 'Unknown error')}"

        except requests.Timeout:
            return "Slack request timed out."
        except Exception as e:
            logger.error("Slack error: %s", e)
            return f"Slack error: {e}"

    def _resolve_channel(self, channel: str) -> str | None:
        """Convert channel name to ID."""
        # If it starts with @, it's a user DM
        if channel.startswith("@"):
            user_id = channel[1:]
            return self._find_user_id(user_id)

        # If it starts with C, G, or D it's already an ID
        if channel[0] in ("C", "G", "D"):
            return channel

        # Otherwise search for channel
        try:
            response = requests.get(
                "https://slack.com/api/conversations.list",
                headers=HEADERS,
                params={"exclude_archived": True, "types": "public_channel,private_channel"},
                timeout=10,
            )
            data = response.json()

            if not data.get("ok"):
                return None

            # Match by name
            for ch in data.get("channels", []):
                if ch.get("name") == channel:
                    return ch["id"]

            return None

        except Exception:
            return None

    def _find_user_id(self, username: str) -> str | None:
        """Find user ID by username."""
        try:
            response = requests.get(
                "https://slack.com/api/users.list",
                headers=HEADERS,
                timeout=10,
            )
            data = response.json()

            if not data.get("ok"):
                return None

            for member in data.get("members", []):
                if member.get("name") == username.lower():
                    return member["id"]
                # Also check display name
                profile = member.get("profile", {})
                if profile.get("display_name", "").lower() == username.lower():
                    return member["id"]

            return None

        except Exception:
            return None

    def _list_channels(self) -> str:
        try:
            response = requests.get(
                "https://slack.com/api/conversations.list",
                headers=HEADERS,
                params={"exclude_archived": True, "types": "public_channel,private_channel"},
                timeout=10,
            )
            data = response.json()

            if not data.get("ok"):
                return f"Slack error: {data.get('error', 'Unknown error')}"

            channels = data.get("channels", [])
            if not channels:
                return "No channels found."

            lines = [f"#{ch['name']} (ID: {ch['id']})" for ch in channels[:20]]
            return "Available channels:\n\n" + "\n".join(lines)

        except requests.Timeout:
            return "Slack request timed out."
        except Exception as e:
            return f"Slack error: {e}"

    def _status(self) -> str:
        if not self.token:
            return "Slack bot token not configured."

        try:
            response = requests.get(
                "https://slack.com/api/auth.test",
                headers=HEADERS,
                timeout=10,
            )
            data = response.json()

            if data.get("ok"):
                return (
                    f"Slack connected!\n"
                    f"Bot: @{data.get('user')}\n"
                    f"Workspace: {data.get('team')}"
                )
            else:
                return f"Slack error: {data.get('error', 'Authentication failed')}"

        except Exception as e:
            return f"Slack check failed: {e}"

"""
jarvis/plugins/notify.py - Send desktop toast/balloon notifications.

Tools: send_notification
"""
from __future__ import annotations

import logging
import os
import subprocess
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.notify")


class NotifyPlugin(Plugin):
    name = "notify"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "send_notification",
                "description": (
                    "Send a desktop notification (Windows toast / balloon). "
                    "Use to alert the user when a background task completes, a timer fires, "
                    "or something important happens."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "message": {"type": "string"},
                        "duration": {
                            "type": "integer",
                            "description": "Seconds to show the notification (default 5)",
                            "default": 5,
                        },
                    },
                    "required": ["title", "message"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "send_notification":
            return self._notify(
                args["title"], args["message"], int(args.get("duration", 5))
            )
        return f"Unknown notify tool: {tool_name}"

    def _notify(self, title: str, message: str, duration: int) -> str:
        # Try plyer (cross-platform)
        try:
            from plyer import notification as plyer_notify
            plyer_notify.notify(title=title, message=message, timeout=duration)
            return f"Notification sent: '{title}'"
        except ImportError:
            pass
        except Exception as e:
            logger.warning("plyer notification failed: %s", e)

        # Windows fallback via PowerShell balloon tooltip
        if os.name == "nt":
            try:
                safe_title = title.replace("'", "").replace('"', "")
                safe_msg = message.replace("'", "").replace('"', "")
                ps = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$n = New-Object System.Windows.Forms.NotifyIcon; "
                    "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                    "$n.Visible = $true; "
                    f"$n.ShowBalloonTip({duration * 1000}, '{safe_title}', '{safe_msg}', "
                    "[System.Windows.Forms.ToolTipIcon]::None); "
                    f"Start-Sleep -Seconds {duration}; "
                    "$n.Dispose()"
                )
                flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
                subprocess.Popen(
                    ["powershell", "-WindowStyle", "Hidden", "-Command", ps],
                    creationflags=flags,
                )
                return f"Notification sent: '{title}'"
            except Exception as e:
                return f"Notification failed: {e}"

        return f"No notification backend available. Message: {title} — {message}"

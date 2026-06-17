"""
jarvis/plugins/system_power.py - WiFi info, disk scanning, USB drives, battery.

Tools: list_wifi_networks, disk_cleanup_scan, list_usb_drives, eject_drive, get_battery_info
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.system_power")


class SystemPowerPlugin(Plugin):
    name = "system_power"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "scan_wifi",
                "description": "List available WiFi networks and the currently connected network. Windows only.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "disk_cleanup_scan",
                "description": (
                    "Scan a directory for large files that could be cleaned up. "
                    "Returns a report only — does NOT delete anything. Safe to run anytime."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "directory": {
                            "type": "string",
                            "description": "Directory to scan (default: user Temp folder)",
                        },
                        "top_n": {"type": "integer", "default": 20},
                        "min_size_mb": {"type": "number", "default": 10},
                    },
                },
            },
            {
                "name": "list_usb_drives",
                "description": "List connected removable/USB drives and their free space.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "eject_drive",
                "description": "Safely eject a USB drive by drive letter (e.g. 'E').",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "drive_letter": {"type": "string", "description": "Drive letter, e.g. 'E' or 'E:'"},
                    },
                    "required": ["drive_letter"],
                },
            },
            {
                "name": "get_battery_info",
                "description": "Get battery percentage, charging status, and time remaining.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "scan_wifi":
                return self._list_wifi()
            case "disk_cleanup_scan":
                return self._disk_scan(args)
            case "list_usb_drives":
                return self._list_usb()
            case "eject_drive":
                return self._eject(args["drive_letter"])
            case "get_battery_info":
                return self._battery()
        return f"Unknown system_power tool: {tool_name}"

    def _list_wifi(self) -> str:
        if os.name != "nt":
            return "WiFi listing only supported on Windows."
        try:
            r = subprocess.run(
                ["netsh", "wlan", "show", "networks", "mode=bssid"],
                capture_output=True, text=True, timeout=10,
            )
            return r.stdout.strip() or "No WiFi networks found."
        except Exception as e:
            return f"WiFi scan error: {e}"

    def _disk_scan(self, args: dict) -> str:
        directory = args.get("directory") or str(Path.home() / "AppData" / "Local" / "Temp")
        top_n = int(args.get("top_n", 20))
        min_bytes = int(float(args.get("min_size_mb", 10)) * 1024 * 1024)
        base = Path(directory).expanduser()
        if not base.exists():
            return f"Directory not found: {directory}"

        large = []
        total = 0
        try:
            for f in base.rglob("*"):
                if f.is_file():
                    try:
                        sz = f.stat().st_size
                        total += sz
                        if sz >= min_bytes:
                            large.append((sz, f))
                    except (PermissionError, OSError):
                        pass
        except Exception as e:
            return f"Scan error: {e}"

        large.sort(reverse=True)
        lines = [
            f"Scan of {base}",
            f"Total scanned: {total // (1024 * 1024)}MB",
            f"Files >= {args.get('min_size_mb', 10)}MB: {len(large)}",
            "",
        ]
        for sz, f in large[:top_n]:
            lines.append(f"  {sz // (1024 * 1024):>5}MB  {f}")
        if not large:
            lines.append("  No files above threshold.")
        lines.append("\nNothing was deleted. Ask Jarvis to delete specific files if you want to clean up.")
        return "\n".join(lines)

    def _list_usb(self) -> str:
        try:
            import psutil
        except ImportError:
            return "psutil not installed."
        drives = []
        for part in psutil.disk_partitions():
            opts = part.opts.lower()
            if "removable" in opts or "usb" in opts:
                try:
                    u = psutil.disk_usage(part.mountpoint)
                    drives.append(
                        f"{part.device} ({part.mountpoint}) — "
                        f"{u.free / 1024**3:.1f}GB free / {u.total / 1024**3:.1f}GB total"
                    )
                except Exception:
                    drives.append(f"{part.device} — usage unavailable")
        return "\n".join(drives) if drives else "No removable drives detected."

    def _eject(self, drive_letter: str) -> str:
        if os.name != "nt":
            return "Eject only supported on Windows."
        letter = drive_letter.strip(":").upper()
        try:
            subprocess.run(
                [
                    "powershell", "-Command",
                    f"$shell = New-Object -ComObject Shell.Application; "
                    f"$shell.Namespace(17).ParseName('{letter}:').InvokeVerb('Eject')",
                ],
                capture_output=True, timeout=15,
            )
            return f"Eject command sent to {letter}:. Safe to remove."
        except Exception as e:
            return f"Eject failed: {e}"

    def _battery(self) -> str:
        try:
            import psutil
        except ImportError:
            return "psutil not installed."
        bat = psutil.sensors_battery()
        if bat is None:
            return "No battery detected (desktop or info unavailable)."
        status = "Charging" if bat.power_plugged else "Discharging"
        if bat.secsleft == psutil.POWER_TIME_UNLIMITED:
            time_str = "fully charged"
        elif bat.secsleft == psutil.POWER_TIME_UNKNOWN:
            time_str = "time unknown"
        else:
            h, m = divmod(bat.secsleft // 60, 60)
            time_str = f"{h}h {m}m remaining"
        return f"Battery: {bat.percent:.0f}% — {status} — {time_str}"

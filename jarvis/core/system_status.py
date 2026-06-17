"""
jarvis/core/system_status.py - System health monitoring utilities.

Cross-platform helpers for:
  - Internet connectivity check
  - CPU temperature (Pi thermal zone / psutil fallback)
  - Disk free space
  - Uptime formatting
  - Timezone-aware timestamps
"""
from __future__ import annotations

import logging
import os
import platform
import socket
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger("jarvis.system_status")


def check_internet(host: str = "8.8.8.8", port: int = 53, timeout: float = 3.0) -> bool:
    """
    Check internet connectivity by attempting a TCP connection to Google DNS.
    Returns True if connected, False otherwise.
    Non-blocking — fails fast on timeout.
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, port))
        sock.close()
        return True
    except (socket.error, socket.timeout, OSError):
        return False


def get_cpu_temperature_c() -> Optional[float]:
    """
    Read CPU temperature in Celsius.
    - Raspberry Pi: reads from /sys/class/thermal/thermal_zone0/temp
    - Windows/Mac: uses psutil if available
    - Returns None if not available
    """
    # Linux / Raspberry Pi — direct sysfs read (no dependencies)
    thermal_path = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal_path.exists():
        try:
            raw = thermal_path.read_text().strip()
            return float(raw) / 1000.0  # millidegrees to degrees
        except (ValueError, OSError) as e:
            logger.debug("Could not read thermal zone: %s", e)

    # Fallback: psutil (works on Windows with some CPU drivers)
    try:
        import psutil
        temps = psutil.sensors_temperatures()
        if temps:
            for name, entries in temps.items():
                for entry in entries:
                    if entry.current > 0:
                        return entry.current
    except (ImportError, AttributeError):
        pass

    return None


def get_disk_free_mb(path: str = "/") -> float:
    """
    Get free disk space in MB at the given path.
    Defaults to root on Linux, C: drive on Windows.
    """
    if os.name == "nt":
        path = os.environ.get("SYSTEMDRIVE", "C:\\")

    try:
        import shutil
        usage = shutil.disk_usage(path)
        return usage.free / (1024 * 1024)
    except Exception as e:
        logger.warning("Could not check disk space: %s", e)
        return 0.0


def format_uptime(start_time: float) -> str:
    """
    Format uptime from a start_time (epoch) to a human-readable string.
    Example: "2h 15m 30s"
    """
    elapsed = int(time.time() - start_time)
    if elapsed < 0:
        return "0s"

    days, remainder = divmod(elapsed, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")

    return " ".join(parts)


def get_local_timestamp() -> str:
    """Return a timezone-aware ISO timestamp string."""
    return datetime.now().astimezone().isoformat()


def get_system_summary() -> str:
    """
    Build a one-line system summary for startup banner.
    Example: "Pi 4 | 41°C | 12.3 GB free | Internet OK"
    """
    parts = []

    # Platform
    arch = platform.machine()
    if "arm" in arch.lower() or "aarch" in arch.lower():
        parts.append(f"RPi ({arch})")
    else:
        parts.append(f"{platform.system()} ({arch})")

    # Temperature
    temp = get_cpu_temperature_c()
    if temp is not None:
        parts.append(f"{temp:.0f}°C")

    # Disk
    disk_mb = get_disk_free_mb()
    if disk_mb > 1024:
        parts.append(f"{disk_mb / 1024:.1f} GB free")
    elif disk_mb > 0:
        parts.append(f"{disk_mb:.0f} MB free")

    # Internet
    if check_internet():
        parts.append("Internet OK")
    else:
        parts.append("OFFLINE")

    return " | ".join(parts)

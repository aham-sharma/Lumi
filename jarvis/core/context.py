"""
jarvis/core/context.py - Passive screen awareness.

Background thread runs every 3 seconds, tracking the currently active window.
Stores: {"app": "...", "title": "..."}

Other modules import get_current_context() to inject this into prompts,
so Jarvis knows what's on screen when the user says "explain this" or
"close that tab" without having to ask.

Uses pygetwindow for active-window detection when available.
"""
from __future__ import annotations

import logging
import threading

logger = logging.getLogger("jarvis.context")

try:
    import pygetwindow as gw
except ImportError:
    gw = None

# FIX: Linux/ARM fallback using xdotool when pygetwindow is unavailable
_xdotool_available = False
if gw is None:
    import subprocess
    import shutil
    if shutil.which("xdotool"):
        _xdotool_available = True
        logger.info("Using xdotool for screen context (pygetwindow unavailable)")
    else:
        logger.warning("pygetwindow not installed and xdotool not found - screen context disabled.")

# Global - written by background thread, read by anyone
current_context: dict[str, str] = {"app": "unknown", "title": "unknown"}
_context_lock = threading.Lock()
_shutdown_event = threading.Event()


def _get_active_window_xdotool() -> tuple[str, str]:
    """Get active window info via xdotool on Linux."""
    try:
        win_id = subprocess.check_output(
            ["xdotool", "getactivewindow"], stderr=subprocess.DEVNULL, timeout=2
        ).decode().strip()
        title = subprocess.check_output(
            ["xdotool", "getactivewindow", "getwindowname"], stderr=subprocess.DEVNULL, timeout=2
        ).decode().strip()
        # Extract app name from title (last segment after " - ")
        app = title.split(" - ")[-1].strip() if " - " in title else title.split()[0] if title else "unknown"
        return app or "unknown", title or "unknown"
    except Exception:
        return "unknown", "unknown"


def _poll_context():
    """Every 3 seconds, record the active window title and process name."""
    if gw is None and not _xdotool_available:
        with _context_lock:
            current_context["app"] = "unknown"
            current_context["title"] = "unknown"
        return

    while not _shutdown_event.is_set():
        try:
            if gw is not None:
                focused = gw.getActiveWindow()
                if focused is not None:
                    app_name = focused.title.split(" - ")[-1].strip() if " - " in focused.title else ""
                    if not app_name:
                        app_name = focused.title.split()[0] if focused.title else "unknown"

                    with _context_lock:
                        current_context["app"] = app_name or "unknown"
                        current_context["title"] = focused.title or "unknown"
                else:
                    with _context_lock:
                        current_context["app"] = "desktop"
                        current_context["title"] = "desktop"
            elif _xdotool_available:
                app, title = _get_active_window_xdotool()
                with _context_lock:
                    current_context["app"] = app
                    current_context["title"] = title
        except Exception as e:
            logger.debug("Context poll error: %s", e)

        _shutdown_event.wait(timeout=3.0)


def screen_context_available() -> bool:
    """Return True when screen context dependencies are available."""
    return gw is not None or _xdotool_available


def start_context_monitor():
    """Call from main.py at startup. Starts the background polling thread."""
    if gw is None and not _xdotool_available:
        logger.info("Screen awareness monitor disabled.")
        return

    _shutdown_event.clear()
    t = threading.Thread(target=_poll_context, daemon=True, name="context-monitor")
    t.start()
    logger.info("Screen awareness monitor started.")


def stop_context_monitor():
    """Call at shutdown."""
    _shutdown_event.set()


def get_current_context() -> dict[str, str]:
    """
    Returns {"app": "...", "title": "..."} for the currently focused window.
    Thread-safe snapshot.
    """
    with _context_lock:
        return dict(current_context)


def context_summary() -> str:
    """
    Returns a formatted string for injection into the AI system prompt.
    Returns "No active window detected." if nothing is tracked.
    """
    with _context_lock:
        if current_context.get("app", "unknown") == "unknown":
            return ""
        app = current_context.get("app", "unknown")
        title = current_context.get("title", "")
        if title and title != app:
            return f"Currently active window: {app} - {title}"
        return f"Currently active app: {app}"

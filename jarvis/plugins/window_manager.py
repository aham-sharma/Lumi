"""
jarvis/plugins/window_manager.py - List, focus, resize, and close windows by title.

Solves the problem where computer_find_and_click clicks in the wrong window
because nothing brought the target window to the front first.
Always call focus_window BEFORE using computer_use tools on a specific app.

Uses pygetwindow (already in requirements).
"""
from __future__ import annotations

import logging
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.windows")


class WindowManagerPlugin(Plugin):
    name = "window_manager"

    def startup(self) -> None:
        try:
            import pygetwindow as gw
            _ = gw.getAllTitles()
            logger.info("Window manager ready (pygetwindow).")
        except Exception as e:
            logger.warning("pygetwindow unavailable: %s", e)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "list_windows",
                "description": (
                    "List all currently open windows with their titles. "
                    "Use this to discover what's running before focusing or closing a specific window."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "focus_window",
                "description": (
                    "Bring a window to the front and give it focus by title (fuzzy match). "
                    "ALWAYS call this before using computer_use tools on a specific app — "
                    "otherwise clicks may land on the wrong window. "
                    "Example: focus_window('PowerPoint') before clicking in PowerPoint."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Window title or partial title to match"},
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "get_active_window",
                "description": "Get the title of the currently focused/active window.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "maximize_window",
                "description": "Maximize a window by title.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Window title or partial title"},
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "minimize_window",
                "description": "Minimize a window by title.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Window title or partial title"},
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "close_window",
                "description": "Close a window by title (sends close signal, same as clicking X).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Window title or partial title"},
                    },
                    "required": ["title"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        try:
            import pygetwindow as gw
        except ImportError:
            return "pygetwindow not installed. Run: pip install pygetwindow"

        match tool_name:
            case "list_windows":
                return self._list_windows(gw)
            case "focus_window":
                return self._focus(gw, args["title"])
            case "get_active_window":
                return self._get_active(gw)
            case "maximize_window":
                return self._action(gw, args["title"], "maximize")
            case "minimize_window":
                return self._action(gw, args["title"], "minimize")
            case "close_window":
                return self._action(gw, args["title"], "close")
            case _:
                return f"Unknown window_manager tool: {tool_name}"

    def _find_window(self, gw: Any, title: str):
        """Fuzzy match: find best window whose title contains `title` (case-insensitive)."""
        query = title.lower()
        matches = [w for w in gw.getAllWindows() if query in w.title.lower() and w.title.strip()]
        if not matches:
            return None
        # Prefer exact title match, then longest title match (most specific)
        matches.sort(key=lambda w: (query == w.title.lower(), len(w.title)), reverse=True)
        return matches[0]

    def _list_windows(self, gw: Any) -> str:
        titles = sorted(set(t for t in gw.getAllTitles() if t.strip()))
        if not titles:
            return "No open windows found."
        return "Open windows:\n" + "\n".join(f"  • {t}" for t in titles)

    def _get_active(self, gw: Any) -> str:
        try:
            win = gw.getActiveWindow()
            if win:
                return f"Active window: {win.title}"
            return "No active window detected."
        except Exception as e:
            return f"Could not get active window: {e}"

    def _focus(self, gw: Any, title: str) -> str:
        win = self._find_window(gw, title)
        if not win:
            return f"No window found matching '{title}'."
        try:
            if win.isMinimized:
                win.restore()
            win.activate()
            return f"Focused: {win.title}"
        except Exception as e:
            # Try win32 fallback on Windows
            try:
                import ctypes
                hwnd = win._hWnd
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                return f"Focused: {win.title}"
            except Exception:
                return f"Could not focus '{win.title}': {e}"

    def _action(self, gw: Any, title: str, action: str) -> str:
        win = self._find_window(gw, title)
        if not win:
            return f"No window found matching '{title}'."
        try:
            if action == "maximize":
                win.maximize()
                return f"Maximized: {win.title}"
            elif action == "minimize":
                win.minimize()
                return f"Minimized: {win.title}"
            elif action == "close":
                win.close()
                return f"Closed: {win.title}"
        except Exception as e:
            return f"Could not {action} '{win.title}': {e}"
        return "Done."

"""
jarvis/plugins/system_control.py - OS-level control.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.activity import log_activity
from ..core.approvals import enqueue_approval, register_approval_handler
from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.permissions import enforce_confirmation

logger = logging.getLogger("jarvis.system")

_PLATFORM = platform.system()

_power_cancel_event = threading.Event()
_power_confirm_required = {"shutdown", "restart"}


class SystemControlPlugin(Plugin):
    name = "system_control"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "take_screenshot",
                "description": "Take a screenshot, optionally open it, and optionally analyze what is on screen.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "open_after": {
                            "type": "boolean",
                            "description": "Open the screenshot in the default image viewer after saving.",
                            "default": False,
                        },
                        "analyze": {
                            "type": "boolean",
                            "description": "Use AI vision to describe what is on the screen.",
                            "default": False,
                        },
                        "filename": {
                            "type": "string",
                            "description": "Optional custom filename without extension.",
                        },
                    },
                },
            },
            {
                "name": "clipboard_read",
                "description": "Read the contents of the clipboard.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "clipboard_write",
                "description": "Write text to the clipboard.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to copy to clipboard"},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "type_text",
                "description": "Type text at the current cursor position. Supports Unicode/non-ASCII characters.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "interval": {"type": "number", "description": "Seconds between keystrokes, default 0.03", "default": 0.03},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "power_action",
                "description": "Shutdown, restart, sleep, or lock the computer. Destructive actions (shutdown, restart) require confirm=true.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["shutdown", "restart", "sleep", "lock", "cancel"],
                        },
                        "delay_seconds": {"type": "integer", "description": "Delay before action, default 5", "default": 5},
                        "confirm": {"type": "boolean", "description": "Required=true for shutdown/restart to execute", "default": False},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "system_focus_window",
                "description": "Bring a specific application window to the foreground.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "description": "Partial window title to match"},
                    },
                    "required": ["app_name"],
                },
            },
            {
                "name": "minimize_all",
                "description": "Minimize all windows and show the desktop.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_system_info",
                "description": "Get CPU, RAM, disk usage and battery info.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "list_open_windows",
                "description": "List all currently open windows with their titles. Use to see what's open on screen.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "list_processes",
                "description": (
                    "List running processes with CPU and memory usage. "
                    "Use to see what's running, find a process name, or check resource usage."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filter": {
                            "type": "string",
                            "description": "Optional: filter by process name (partial match)",
                        },
                        "top": {
                            "type": "integer",
                            "description": "Show top N processes by CPU usage (default 15)",
                            "default": 15,
                        },
                    },
                },
            },
            {
                "name": "kill_process",
                "description": "Kill a running process by name or PID. Use with caution.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name_or_pid": {
                            "type": "string",
                            "description": "Process name (e.g. 'notepad.exe') or PID number",
                        },
                    },
                    "required": ["name_or_pid"],
                },
            },
            {
                "name": "resize_window",
                "description": "Resize and/or move a window by its title.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "description": "Partial window title to match"},
                        "width": {"type": "integer", "description": "New width in pixels"},
                        "height": {"type": "integer", "description": "New height in pixels"},
                        "x": {"type": "integer", "description": "Left position (optional)"},
                        "y": {"type": "integer", "description": "Top position (optional)"},
                        "maximize": {"type": "boolean", "description": "Maximize the window", "default": False},
                        "minimize": {"type": "boolean", "description": "Minimize the window", "default": False},
                    },
                    "required": ["app_name"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "take_screenshot":
                return self._screenshot(
                    open_after=args.get("open_after", False),
                    analyze=args.get("analyze", False),
                    filename=args.get("filename"),
                )
            case "clipboard_read":
                return self._clipboard_read()
            case "clipboard_write":
                return self._clipboard_write(args["text"])
            case "type_text":
                return self._type_text(args["text"], args.get("interval", 0.03))
            case "power_action":
                return self._power(args["action"], args.get("delay_seconds", 5), args.get("confirm", False))
            case "system_focus_window":
                return self._focus(args["app_name"])
            case "minimize_all":
                return self._minimize_all()
            case "get_system_info":
                return self._sysinfo()
            case "list_open_windows":
                return self._list_windows()
            case "list_processes":
                return self._list_processes(args.get("filter"), int(args.get("top", 15)))
            case "kill_process":
                return self._kill_process(str(args["name_or_pid"]))
            case "resize_window":
                return self._resize_window(
                    args["app_name"],
                    args.get("width"), args.get("height"),
                    args.get("x"), args.get("y"),
                    bool(args.get("maximize", False)),
                    bool(args.get("minimize", False)),
                )
        return "Unknown system command."

    # ── Screenshot ─────────────────────────────────────────────────────────────
    def _screenshot(self, open_after: bool, analyze: bool, filename: str | None) -> str:
        try:
            import pyautogui
            save_dir = Path(
                cfg.get("system", "screenshot_dir", default="~/Pictures/Jarvis")
            ).expanduser()
            save_dir.mkdir(parents=True, exist_ok=True)

            ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
            name = filename or f"screenshot_{ts}"
            # Strip any extension the AI may have included before adding .png
            name = Path(name).stem
            path = save_dir / f"{name}.png"

            img = pyautogui.screenshot()
            img.save(str(path))

            if open_after:
                try:
                    if _PLATFORM == "Windows":
                        os.startfile(str(path))
                    elif _PLATFORM == "Darwin":
                        subprocess.Popen(["open", str(path)])
                    else:
                        subprocess.Popen(["xdg-open", str(path)])
                except Exception as e:
                    logger.warning("Could not open screenshot: %s", e)

            if analyze:
                # FIX: Delegate to VisionPlugin._analyze_image instead of duplicating
                # Gemini vision logic here — keeps one consistent vision backend
                return self._analyze_via_vision_plugin(str(path))

            opened = " and opened it" if open_after else ""
            log_activity("action", "completed", "take_screenshot", f"Saved screenshot to {path}.", {"path": str(path), "opened": open_after})
            return f"Screenshot saved{opened}: {path}"

        except ImportError:
            return "pyautogui not installed. Run: pip install pyautogui"
        except Exception as e:
            return f"Screenshot failed: {e}"

    def _analyze_via_vision_plugin(self, path: str) -> str:
        """
        Reuse VisionPlugin for screen analysis instead of a separate Gemini
        integration. This keeps a single vision backend and removes duplicated code.
        """
        try:
            from .screen_vision import ScreenVisionPlugin
            vp = ScreenVisionPlugin()
            return vp._analyze_image(
                path,
                "Describe what is on this screen briefly. Focus on main content and any visible text."
            )
        except Exception as e:
            return f"Screenshot saved to {path} but vision analysis failed: {e}"

    # ── Clipboard ──────────────────────────────────────────────────────────────
    def _clipboard_read(self) -> str:
        try:
            import pyperclip
            text = pyperclip.paste()
            if not text:
                return "Clipboard is empty."
            if len(text) > 300:
                return f"Clipboard has {len(text)} chars. First 300: {text[:300]}..."
            return f"Clipboard: {text}"
        except ImportError:
            return "pyperclip not installed. Run: pip install pyperclip"
        except Exception as e:
            return f"Clipboard read failed: {e}"

    def _clipboard_write(self, text: str) -> str:
        try:
            import pyperclip
            pyperclip.copy(text)
            log_activity("action", "completed", "clipboard_write", f"Copied {len(text)} characters to clipboard.", {"length": len(text)})
            return f"Copied to clipboard: {text[:80]}{'...' if len(text) > 80 else ''}"
        except ImportError:
            return "pyperclip not installed. Run: pip install pyperclip"
        except Exception as e:
            return f"Clipboard write failed: {e}"

    # ── Typing ─────────────────────────────────────────────────────────────────
    def _type_text(self, text: str, interval: float) -> str:
        """
        FIX: pyautogui.typewrite does not support Unicode / non-ASCII characters —
        it silently drops them. We now use clipboard paste as a universal fallback
        which works for any language including Hindi, Arabic, etc.
        """
        try:
            import time
            import pyperclip
            import pyautogui

            time.sleep(0.5)

            # Check if text is pure ASCII — typewrite is fine for ASCII
            if text.isascii():
                pyautogui.typewrite(text, interval=interval)
            else:
                # FIX: For Unicode, copy to clipboard and paste — works universally
                original_clipboard = pyperclip.paste()
                pyperclip.copy(text)
                time.sleep(0.1)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.2)
                # Restore original clipboard contents
                pyperclip.copy(original_clipboard)

            log_activity("action", "completed", "type_text", f"Typed {len(text)} characters.", {"length": len(text)})
            return f"Typed {len(text)} characters."

        except ImportError as e:
            return f"Missing dependency: {e}. Run: pip install pyautogui pyperclip"
        except Exception as e:
            return f"Typing failed: {e}"

    # ── Power ──────────────────────────────────────────────────────────────────
    def _power(self, action: str, delay: int, confirm: bool, approved_via_queue: bool = False) -> str:
        global _power_cancel_event

        # FIX: Validate delay is a safe integer to prevent shell injection
        try:
            delay = int(delay)
        except (ValueError, TypeError):
            return "Invalid delay value."
        if not (0 <= delay <= 3600):
            return "Delay must be between 0 and 3600 seconds."

        # Support cancelling a pending power action
        if action == "cancel":
            _power_cancel_event.set()
            return "Pending power action cancelled."

        # Require explicit confirmation for destructive actions
        if action in _power_confirm_required and not approved_via_queue:
            preview = f"{action} the computer in {delay} seconds"
            allowed, response = enforce_confirmation(f"power_{action}", confirm, preview=preview)
            if not allowed:
                approval_id = enqueue_approval(
                    f"power_{action}",
                    preview,
                    payload={"action": action, "delay": delay},
                )
                return f"{response} Approval ID: {approval_id}"

        cmds = {
            "Windows": {
                "shutdown": f"shutdown /s /t {delay}",
                "restart":  f"shutdown /r /t {delay}",
                "sleep":    "rundll32.exe powrprof.dll,SetSuspendState 0,1,0",
                "lock":     "rundll32.exe user32.dll,LockWorkStation",
            },
            "Linux": {
                "shutdown": f"shutdown -h +{delay // 60 or 1}",
                "restart":  f"shutdown -r +{delay // 60 or 1}",
                "sleep":    "systemctl suspend",
                "lock":     "loginctl lock-session",
            },
            "Darwin": {
                "shutdown": f"sudo shutdown -h +{delay // 60 or 1}",
                "restart":  f"sudo shutdown -r +{delay // 60 or 1}",
                "sleep":    "pmset sleepnow",
                "lock":     "pmset displaysleepnow",
            },
        }
        cmd = cmds.get(_PLATFORM, {}).get(action)
        if not cmd:
            return f"'{action}' not supported on {_PLATFORM}."

        # FIX: Reset the cancel event and pass it into the thread so the action
        # can be cancelled by calling power_action with action="cancel"
        _power_cancel_event = threading.Event()
        cancel_event = _power_cancel_event

        def _run():
            if cancel_event.wait(timeout=delay):
                logger.info("Power action '%s' was cancelled.", action)
                log_activity("action", "cancelled", f"power_{action}", f"Cancelled {action} before execution.")
                return
            subprocess.run(cmd, shell=True)

        log_activity("action", "running", f"power_{action}", f"Scheduled {action} in {delay} seconds.")
        threading.Thread(target=_run, daemon=True).start()
        return f"{action.title()} in {delay} seconds. Say 'cancel shutdown' to abort."


    # ── Window management ──────────────────────────────────────────────────────
    def _focus(self, app_name: str) -> str:
        try:
            import pygetwindow as gw
            matches = [w for w in gw.getAllWindows() if app_name.lower() in w.title.lower()]
            if not matches:
                return f"No window found matching '{app_name}'."
            matches[0].activate()
            log_activity("action", "completed", "focus_window", f"Focused window '{matches[0].title}'.", {"app_name": app_name})
            return f"Focused: {matches[0].title}"
        except ImportError:
            return "pygetwindow not installed. Run: pip install pygetwindow"
        except Exception as e:
            return f"Could not focus window: {e}"

    def _minimize_all(self) -> str:
        try:
            if _PLATFORM == "Windows":
                import pyautogui
                pyautogui.hotkey("win", "d")
                log_activity("action", "completed", "minimize_all", "Minimized all windows.")
                return "Showing desktop."
            elif _PLATFORM == "Linux":
                subprocess.run(["wmctrl", "-k", "on"])
                log_activity("action", "completed", "minimize_all", "Minimized all windows.")
                return "Minimized all windows."
            elif _PLATFORM == "Darwin":
                subprocess.run(["osascript", "-e",
                    'tell application "Finder" to set miniaturized of every window to true'])
                log_activity("action", "completed", "minimize_all", "Minimized all windows.")
                return "Minimized all windows."
        except Exception as e:
            return f"Could not minimize windows: {e}"
        return "Platform not supported."

    # ── System info ────────────────────────────────────────────────────────────
    def _sysinfo(self) -> str:
        try:
            import psutil
            cpu  = psutil.cpu_percent(interval=1)
            ram  = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            info = [
                f"CPU: {cpu:.0f}%",
                f"RAM: {ram.percent:.0f}% ({ram.used // 1024**3:.1f} / {ram.total // 1024**3:.1f} GB)",
                f"Disk: {disk.percent:.0f}% ({disk.used // 1024**3:.0f} / {disk.total // 1024**3:.0f} GB)",
            ]
            try:
                bat = psutil.sensors_battery()
                if bat:
                    info.append(
                        f"Battery: {bat.percent:.0f}% "
                        f"({'charging' if bat.power_plugged else 'on battery'})"
                    )
            except Exception:
                pass
            return " | ".join(info)
        except ImportError:
            return "psutil not installed. Run: pip install psutil"
        except Exception as e:
            return f"System info failed: {e}"

    def _list_windows(self) -> str:
        try:
            import pygetwindow as gw
            windows = [w for w in gw.getAllWindows() if w.title.strip()]
            if not windows:
                return "No open windows found."
            titles = sorted(set(w.title for w in windows if w.title.strip()))
            return f"{len(titles)} open window(s): " + " | ".join(titles[:20])
        except ImportError:
            return "pygetwindow not installed. Run: pip install pygetwindow"
        except Exception as e:
            return f"Could not list windows: {e}"

    def _list_processes(self, name_filter: str | None, top: int) -> str:
        try:
            import psutil
            procs = []
            for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
                try:
                    info = p.info
                    if name_filter and name_filter.lower() not in info["name"].lower():
                        continue
                    mem_mb = (info["memory_info"].rss if info["memory_info"] else 0) / 1024 / 1024
                    procs.append((info["cpu_percent"], info["pid"], info["name"], mem_mb))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

            # Sort by CPU desc, take top N
            procs.sort(reverse=True)
            shown = procs[:top]
            if not shown:
                return f"No processes found{f' matching {name_filter!r}' if name_filter else ''}."
            lines = [f"PID {pid} | {name} | CPU {cpu:.1f}% | RAM {mem:.0f}MB"
                     for cpu, pid, name, mem in shown]
            return f"Top {len(lines)} processes:\n" + "\n".join(lines)
        except ImportError:
            return "psutil not installed. Run: pip install psutil"
        except Exception as e:
            return f"Could not list processes: {e}"

    def _kill_process(self, name_or_pid: str) -> str:
        try:
            import psutil
            # Try as PID first
            try:
                pid = int(name_or_pid)
                p = psutil.Process(pid)
                pname = p.name()
                p.terminate()
                return f"Terminated process {pid} ({pname})."
            except ValueError:
                pass  # Not a number, treat as name

            # Kill by name (all matching)
            killed = []
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    if name_or_pid.lower() in p.info["name"].lower():
                        p.terminate()
                        killed.append(f"{p.info['pid']} ({p.info['name']})")
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

            if killed:
                return f"Terminated: {', '.join(killed)}"
            return f"No process found matching '{name_or_pid}'."
        except ImportError:
            return "psutil not installed. Run: pip install psutil"
        except psutil.AccessDenied:
            return f"Access denied: cannot kill '{name_or_pid}' (try running as administrator)."
        except Exception as e:
            return f"Kill failed: {e}"

    def _resize_window(
        self,
        app_name: str,
        width: int | None,
        height: int | None,
        x: int | None,
        y: int | None,
        maximize: bool,
        minimize: bool,
    ) -> str:
        try:
            import pygetwindow as gw
            matches = [w for w in gw.getAllWindows() if app_name.lower() in w.title.lower() and w.title.strip()]
            if not matches:
                return f"No window matching '{app_name}'."
            win = matches[0]
            win.activate()
            if maximize:
                win.maximize()
                return f"Maximized: {win.title}"
            if minimize:
                win.minimize()
                return f"Minimized: {win.title}"
            if x is not None or y is not None:
                win.moveTo(x if x is not None else win.left, y if y is not None else win.top)
            if width is not None or height is not None:
                win.resizeTo(width if width is not None else win.width, height if height is not None else win.height)
            return f"Resized/moved '{win.title}' to {win.width}x{win.height} at ({win.left},{win.top})."
        except ImportError:
            return "pygetwindow not installed. Run: pip install pygetwindow"
        except Exception as e:
            return f"Window operation failed: {e}"


def _execute_approved_power(payload: dict[str, Any]) -> str:
    plugin = SystemControlPlugin()
    return plugin._power(
        payload["action"],
        int(payload.get("delay", 5)),
        True,
        approved_via_queue=True,
    )


register_approval_handler("power_shutdown", _execute_approved_power)
register_approval_handler("power_restart", _execute_approved_power)

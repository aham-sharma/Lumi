"""
jarvis/plugins/shell.py - Run shell commands (PowerShell on Windows, bash on Linux/Mac).

This is Jarvis's OS-level command line. Enables git, pip, npm, system commands,
scripts, network tools, and anything else the OS can do.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.shell")

_PLATFORM = platform.system()

# Patterns that are truly destructive and should never run
_BLOCKLIST = [
    "format c",
    "format d",
    "format e",
    "rd /s /q c:",
    "del /f /s /q c:",
    "rm -rf /",
    "mkfs",
    ":(){:|:&};:",  # fork bomb
    "dd if=",
    "shred",
    "fdisk",
    "diskpart",
    "bcdedit",
    "net user administrator",
    "reg delete hklm",
]


class ShellPlugin(Plugin):
    name = "shell"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "run_shell",
                "description": (
                    "Run a shell command and return its output. "
                    "On Windows uses PowerShell. On Linux/Mac uses bash. "
                    "Use for: git commands, pip install, npm, system utilities, "
                    "ipconfig/ifconfig, tasklist, netstat, directory operations, "
                    "running scripts, and any OS-level task. "
                    "Timeout is 30 seconds. Returns stdout and stderr."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "The shell command to run",
                        },
                        "working_dir": {
                            "type": "string",
                            "description": "Working directory for the command (optional, defaults to home)",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Timeout in seconds (default 30, max 120)",
                            "default": 30,
                        },
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "run_powershell",
                "description": (
                    "Run a multi-line PowerShell script and return its output. "
                    "Use for complex Windows automation, registry operations, "
                    "WMI queries, scheduled tasks, and advanced system management. "
                    "Timeout is 60 seconds."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "script": {
                            "type": "string",
                            "description": "PowerShell script content (can be multi-line)",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Timeout in seconds (default 60, max 120)",
                            "default": 60,
                        },
                    },
                    "required": ["script"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "run_shell":
                return self._run_shell(
                    args["command"],
                    args.get("working_dir"),
                    min(int(args.get("timeout", 30)), 120),
                )
            case "run_powershell":
                return self._run_powershell(
                    args["script"],
                    min(int(args.get("timeout", 60)), 120),
                )
        return f"Unknown shell tool: {tool_name}"

    def _is_blocked(self, cmd: str) -> str | None:
        lower = cmd.lower()
        for pattern in _BLOCKLIST:
            if pattern in lower:
                return pattern
        return None

    def _run_shell(self, command: str, working_dir: str | None, timeout: int) -> str:
        import sys as _sys
        if not command.strip():
            return "No command provided."

        # Rewrite bare pip commands to use the current Python interpreter (avoids Application Control blocks)
        import re as _re
        command = _re.sub(
            r"(?<!\w)pip(\d*)\s+",
            lambda m: f'"{_sys.executable}" -m pip ',
            command,
        )

        blocked = self._is_blocked(command)
        if blocked:
            return f"Command blocked for safety: '{blocked}' is not allowed."

        cwd = None
        if working_dir:
            from pathlib import Path
            cwd = str(Path(working_dir).expanduser())

        try:
            if _PLATFORM == "Windows":
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    cwd=cwd,
                    encoding="utf-8",
                    errors="replace",
                )
            else:
                proc = subprocess.run(
                    ["bash", "-c", command],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    cwd=cwd,
                    encoding="utf-8",
                    errors="replace",
                )
            return self._format_result(proc, timeout)
        except subprocess.TimeoutExpired:
            return f"Command timed out after {timeout} seconds."
        except FileNotFoundError as e:
            return f"Shell not found: {e}"
        except Exception as e:
            return f"Shell error: {e}"

    def _run_powershell(self, script: str, timeout: int) -> str:
        if not script.strip():
            return "No script provided."

        blocked = self._is_blocked(script)
        if blocked:
            return f"Script blocked for safety: '{blocked}' is not allowed."

        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )
            return self._format_result(proc, timeout)
        except subprocess.TimeoutExpired:
            return f"Script timed out after {timeout} seconds."
        except FileNotFoundError:
            return "PowerShell not found. This tool requires Windows."
        except Exception as e:
            return f"PowerShell error: {e}"

    def _format_result(self, proc: subprocess.CompletedProcess, timeout: int) -> str:
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        rc = proc.returncode

        # Truncate very long outputs
        if len(stdout) > 2000:
            stdout = stdout[:2000] + f"\n… (truncated, {len(proc.stdout)} chars total)"
        if len(stderr) > 500:
            stderr = stderr[:500] + "…"

        if rc == 0:
            if stdout:
                return f"Exit 0.\n{stdout}"
            return "Command completed successfully (no output)."
        else:
            parts = [f"Exit {rc}."]
            if stdout:
                parts.append(f"Output: {stdout}")
            if stderr:
                parts.append(f"Error: {stderr}")
            return "\n".join(parts)

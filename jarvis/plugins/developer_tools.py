"""
jarvis/plugins/developer_tools.py - Git, Docker, and log file analysis.

Tools: git_run, docker_run, read_log_tail, analyze_log
"""
from __future__ import annotations

import logging
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.developer_tools")

_GIT_BLOCKED = {
    "push --force", "push -f", "reset --hard", "clean -f", "clean -fd",
    "branch -D", "filter-branch", "reflog expire", "gc --prune",
}
_DOCKER_BLOCKED = {
    "system prune", "volume prune", "network prune", "container prune",
}


class DeveloperToolsPlugin(Plugin):
    name = "developer_tools"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "git_run",
                "description": (
                    "Run a git command inside a repository. "
                    "Use for: status, log, diff, add, commit, pull, push, branch, checkout, stash, show. "
                    "Destructive commands (force push, reset --hard, clean) are blocked for safety."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "Git args WITHOUT 'git', e.g. 'log --oneline -10' or 'status'",
                        },
                        "repo_path": {
                            "type": "string",
                            "description": "Path to the git repository (default: current directory)",
                        },
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "docker_run",
                "description": (
                    "Run a Docker CLI command. "
                    "Use for: ps, images, logs, start, stop, inspect, stats, exec. "
                    "Destructive prune commands are blocked."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "Docker args WITHOUT 'docker', e.g. 'ps -a' or 'logs my_container'",
                        },
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "read_log_tail",
                "description": "Read the last N lines of any log file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "lines": {"type": "integer", "default": 50},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "analyze_log",
                "description": (
                    "Analyze a log file for errors, warnings, and exceptions. "
                    "Returns counts and the most recent occurrences."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "max_errors": {"type": "integer", "default": 10},
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "git_run":
                return self._git_run(args)
            case "docker_run":
                return self._docker_run(args)
            case "read_log_tail":
                return self._log_tail(args["path"], int(args.get("lines", 50)))
            case "analyze_log":
                return self._analyze_log(args["path"], int(args.get("max_errors", 10)))
        return f"Unknown developer_tools tool: {tool_name}"

    def _git_run(self, args: dict) -> str:
        command = args["command"].strip()
        for blocked in _GIT_BLOCKED:
            if blocked in command:
                return (
                    f"Blocked: 'git {command}' contains a destructive operation ({blocked}). "
                    "Ask explicitly if you really want this."
                )
        repo = Path(args.get("repo_path", ".")).expanduser()
        try:
            parts = shlex.split(command)
            result = subprocess.run(
                ["git"] + parts,
                capture_output=True, text=True, timeout=30, cwd=str(repo),
            )
            out = (result.stdout + result.stderr).strip()
            return out[:3000] if out else "(no output)"
        except FileNotFoundError:
            return "git not found. Install Git and add it to PATH."
        except Exception as e:
            return f"git failed: {e}"

    def _docker_run(self, args: dict) -> str:
        command = args["command"].strip()
        for blocked in _DOCKER_BLOCKED:
            if blocked in command:
                return (
                    f"Blocked: 'docker {command}' is a destructive operation. "
                    "Ask explicitly if you really want this."
                )
        try:
            parts = shlex.split(command)
            result = subprocess.run(
                ["docker"] + parts,
                capture_output=True, text=True, timeout=30,
            )
            out = (result.stdout + result.stderr).strip()
            return out[:3000] if out else "(no output)"
        except FileNotFoundError:
            return "docker not found. Install Docker Desktop."
        except Exception as e:
            return f"docker failed: {e}"

    def _log_tail(self, path: str, lines: int) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
            tail = content.splitlines()[-lines:]
            return "\n".join(tail)
        except Exception as e:
            return f"Could not read log: {e}"

    def _analyze_log(self, path: str, max_errors: int) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"
        try:
            all_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as e:
            return f"Could not read log: {e}"

        err_re = re.compile(r"\b(error|exception|traceback|critical|fatal)\b", re.IGNORECASE)
        warn_re = re.compile(r"\b(warning|warn)\b", re.IGNORECASE)

        errors, warnings = [], []
        for i, line in enumerate(all_lines, 1):
            if err_re.search(line):
                errors.append((i, line.strip()))
            elif warn_re.search(line):
                warnings.append((i, line.strip()))

        out = [
            f"Log: {p.name} ({len(all_lines)} lines)",
            f"Errors/exceptions: {len(errors)}",
            f"Warnings: {len(warnings)}",
        ]
        if errors:
            out.append(f"\nLast {min(max_errors, len(errors))} errors:")
            for lineno, text in errors[-max_errors:]:
                out.append(f"  L{lineno}: {text[:200]}")
        if warnings:
            out.append("\nLast 5 warnings:")
            for lineno, text in warnings[-5:]:
                out.append(f"  L{lineno}: {text[:200]}")
        return "\n".join(out)

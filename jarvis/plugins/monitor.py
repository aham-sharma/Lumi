"""
jarvis/plugins/monitor.py - Watch files and websites for changes via hash snapshots.

Tools: take_snapshot, check_changed, list_snapshots, remove_snapshot
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import urllib.request
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.monitor")

_SNAPSHOTS = Path.home() / ".jarvis" / "snapshots.json"
_HEADERS = {"User-Agent": "Jarvis/1.0"}


class MonitorPlugin(Plugin):
    name = "monitor"

    def startup(self) -> None:
        _SNAPSHOTS.parent.mkdir(parents=True, exist_ok=True)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "take_snapshot",
                "description": (
                    "Snapshot a file or URL so you can check later if it changed. "
                    "Use before 'check_changed'. Works for any file or website."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "File path or URL"},
                        "label": {"type": "string", "description": "Friendly name (optional)"},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "check_changed",
                "description": (
                    "Check if a file or website has changed since the last snapshot. "
                    "Returns CHANGED or UNCHANGED with the snapshot timestamp."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string"},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "list_snapshots",
                "description": "List all currently monitored files and websites.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "remove_snapshot",
                "description": "Stop monitoring a file or website.",
                "input_schema": {
                    "type": "object",
                    "properties": {"target": {"type": "string"}},
                    "required": ["target"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "take_snapshot":
                return self._take(args["target"], args.get("label", ""))
            case "check_changed":
                return self._check(args["target"])
            case "list_snapshots":
                return self._list()
            case "remove_snapshot":
                return self._remove(args["target"])
        return f"Unknown monitor tool: {tool_name}"

    def _load(self) -> dict:
        if _SNAPSHOTS.exists():
            try:
                return json.loads(_SNAPSHOTS.read_text())
            except Exception:
                pass
        return {}

    def _save(self, data: dict) -> None:
        _SNAPSHOTS.write_text(json.dumps(data, indent=2))

    def _hash_target(self, target: str) -> str | None:
        try:
            if target.startswith(("http://", "https://")):
                req = urllib.request.Request(target, headers=_HEADERS)
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = r.read()
            else:
                data = Path(target).expanduser().read_bytes()
            return hashlib.sha256(data).hexdigest()
        except Exception:
            return None

    def _take(self, target: str, label: str) -> str:
        h = self._hash_target(target)
        if h is None:
            return f"Could not access: {target}"
        data = self._load()
        is_url = target.startswith(("http://", "https://"))
        data[target] = {
            "hash": h,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label,
            "type": "url" if is_url else "file",
        }
        self._save(data)
        return f"Snapshot taken for {label or target} (hash: {h[:12]}…)"

    def _check(self, target: str) -> str:
        data = self._load()
        if target not in data:
            return f"No snapshot for '{target}'. Use take_snapshot first."
        entry = data[target]
        current = self._hash_target(target)
        if current is None:
            return f"Could not access {target} to check."
        if current == entry["hash"]:
            return f"UNCHANGED — {entry.get('label') or target} (snapshot from {entry['time']})"
        data[target]["hash"] = current
        data[target]["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._save(data)
        return f"CHANGED — {entry.get('label') or target} has been modified since {entry['time']}!"

    def _list(self) -> str:
        data = self._load()
        if not data:
            return "No snapshots. Use take_snapshot to start monitoring."
        lines = ["Monitored targets:"]
        for target, info in data.items():
            lines.append(f"  [{info['type']}] {info.get('label') or target} — last snapshot: {info['time']}")
        return "\n".join(lines)

    def _remove(self, target: str) -> str:
        data = self._load()
        if target not in data:
            return f"No snapshot for '{target}'."
        del data[target]
        self._save(data)
        return f"Removed snapshot for {target}."

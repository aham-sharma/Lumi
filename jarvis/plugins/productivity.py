"""
jarvis/plugins/productivity.py - Focus mode, habit tracking, and voice journaling.

Tools: focus_mode, log_habit, get_habits, journal_entry, get_journal
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.productivity")

_DATA_DIR = Path.home() / ".jarvis" / "productivity"
_HABITS_FILE = _DATA_DIR / "habits.json"
_JOURNAL_DIR = _DATA_DIR / "journal"

_HOSTS = Path("C:/Windows/System32/drivers/etc/hosts") if os.name == "nt" else Path("/etc/hosts")
_FOCUS_START = "# jarvis-focus-start"
_FOCUS_END = "# jarvis-focus-end"

_DEFAULT_BLOCKED = [
    "youtube.com", "www.youtube.com",
    "instagram.com", "www.instagram.com",
    "twitter.com", "www.twitter.com", "x.com", "www.x.com",
    "reddit.com", "www.reddit.com",
    "facebook.com", "www.facebook.com",
    "tiktok.com", "www.tiktok.com",
    "snapchat.com", "www.snapchat.com",
]


class ProductivityPlugin(Plugin):
    name = "productivity"

    def startup(self) -> None:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        _JOURNAL_DIR.mkdir(parents=True, exist_ok=True)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "focus_mode",
                "description": (
                    "Block distracting websites for a set duration by modifying the hosts file. "
                    "Requires admin/elevated privileges. Auto-unblocks when time is up. "
                    "action='on' starts focus mode, action='off' unblocks immediately."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["on", "off"]},
                        "duration_minutes": {"type": "integer", "default": 25},
                        "sites": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Sites to block (default: YouTube, Instagram, Twitter, Reddit, Facebook, TikTok)",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "log_habit",
                "description": "Mark a habit as done for today (e.g. 'exercise', 'reading', 'meditation').",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "habit": {"type": "string"},
                        "note": {"type": "string", "description": "Optional note about today's session"},
                    },
                    "required": ["habit"],
                },
            },
            {
                "name": "get_habits",
                "description": "View habit streaks, history, and completion rates.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "habit": {"type": "string", "description": "Specific habit (default: all)"},
                        "days": {"type": "integer", "default": 30},
                    },
                },
            },
            {
                "name": "journal_entry",
                "description": "Add a timestamped entry to today's journal. Great for quick voice notes.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "mood": {
                            "type": "string",
                            "enum": ["great", "good", "okay", "bad", "awful"],
                        },
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "get_journal",
                "description": "Read journal entries for a date or the last N days.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "date": {"type": "string", "description": "YYYY-MM-DD (default: today)"},
                        "last_n_days": {"type": "integer"},
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "focus_mode":
                return self._focus_mode(args)
            case "log_habit":
                return self._log_habit(args)
            case "get_habits":
                return self._get_habits(args)
            case "journal_entry":
                return self._journal_entry(args)
            case "get_journal":
                return self._get_journal(args)
        return f"Unknown productivity tool: {tool_name}"

    # ── Focus mode ────────────────────────────────────────────────────────────

    def _focus_mode(self, args: dict) -> str:
        if args["action"] == "off":
            return self._unblock()
        sites = args.get("sites") or _DEFAULT_BLOCKED
        result = self._block(sites)
        if result.startswith("Error"):
            return result
        duration = int(args.get("duration_minutes", 25))
        t = threading.Timer(duration * 60, self._unblock)
        t.daemon = True
        t.start()
        return f"Focus mode ON for {duration} min — {len(sites)} sites blocked. Auto-unblocks when done.\n{result}"

    def _block(self, sites: list[str]) -> str:
        try:
            content = _HOSTS.read_text(encoding="utf-8")
            if _FOCUS_START in content:
                return "Focus mode is already active."
            block_lines = f"\n{_FOCUS_START}\n" + "".join(f"127.0.0.1 {s}\n" for s in sites) + f"{_FOCUS_END}\n"
            _HOSTS.write_text(content + block_lines, encoding="utf-8")
            return f"Blocked {len(sites)} sites."
        except PermissionError:
            return "Error: Run Jarvis as Administrator to modify the hosts file."
        except Exception as e:
            return f"Error blocking sites: {e}"

    def _unblock(self) -> str:
        try:
            content = _HOSTS.read_text(encoding="utf-8")
            if _FOCUS_START not in content:
                return "Focus mode is not active."
            lines, skip = [], False
            for line in content.splitlines(keepends=True):
                if _FOCUS_START in line:
                    skip = True
                elif _FOCUS_END in line:
                    skip = False
                elif not skip:
                    lines.append(line)
            _HOSTS.write_text("".join(lines), encoding="utf-8")
            return "Focus mode OFF. Sites unblocked."
        except PermissionError:
            return "Error: Run Jarvis as Administrator to modify the hosts file."
        except Exception as e:
            return f"Error unblocking: {e}"

    # ── Habits ────────────────────────────────────────────────────────────────

    def _load_habits(self) -> dict:
        if _HABITS_FILE.exists():
            try:
                return json.loads(_HABITS_FILE.read_text())
            except Exception:
                pass
        return {}

    def _save_habits(self, data: dict) -> None:
        _HABITS_FILE.write_text(json.dumps(data, indent=2))

    def _streak(self, entries: list) -> int:
        dates = {e["date"] for e in entries}
        count, day = 0, datetime.date.today()
        while day.isoformat() in dates:
            count += 1
            day -= datetime.timedelta(days=1)
        return count

    def _log_habit(self, args: dict) -> str:
        habit = args["habit"].lower().strip()
        today = datetime.date.today().isoformat()
        data = self._load_habits()
        entries = data.setdefault(habit, [])
        if entries and entries[-1]["date"] == today:
            return f"'{habit}' already logged for today."
        entries.append({"date": today, "note": args.get("note", "")})
        self._save_habits(data)
        streak = self._streak(entries)
        return f"Logged '{habit}'. Current streak: {streak} day{'s' if streak != 1 else ''}."

    def _get_habits(self, args: dict) -> str:
        data = self._load_habits()
        if not data:
            return "No habits tracked yet. Use log_habit to start."
        days = int(args.get("days", 30))
        cutoff = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
        target = args.get("habit", "").lower().strip()
        habits = {target: data[target]} if target and target in data else data

        lines = [f"Habit tracker (last {days} days):"]
        for name, entries in sorted(habits.items()):
            recent = [e for e in entries if e["date"] >= cutoff]
            lines += [
                f"\n{name}:",
                f"  Completions: {len(recent)}/{days} days",
                f"  Streak: {self._streak(entries)} day(s)",
                f"  Last logged: {entries[-1]['date'] if entries else 'never'}",
            ]
        return "\n".join(lines)

    # ── Journal ───────────────────────────────────────────────────────────────

    def _journal_entry(self, args: dict) -> str:
        today = datetime.date.today().isoformat()
        f = _JOURNAL_DIR / f"{today}.md"
        is_new = not f.exists()
        now = datetime.datetime.now().strftime("%H:%M")
        mood = args.get("mood", "")
        header = f"\n## {now}" + (f" [{mood.upper()}]" if mood else "") + "\n"
        with f.open("a", encoding="utf-8") as fh:
            if is_new:
                fh.write(f"# Journal — {today}\n")
            fh.write(header + args["text"] + "\n")
        return f"Journal entry added for {today} at {now}."

    def _get_journal(self, args: dict) -> str:
        if args.get("last_n_days"):
            parts = []
            for i in range(int(args["last_n_days"])):
                d = (datetime.date.today() - datetime.timedelta(days=i)).isoformat()
                f = _JOURNAL_DIR / f"{d}.md"
                if f.exists():
                    parts.append(f.read_text(encoding="utf-8"))
            return "\n\n---\n\n".join(parts) if parts else "No journal entries found."
        date = args.get("date", datetime.date.today().isoformat())
        f = _JOURNAL_DIR / f"{date}.md"
        return f.read_text(encoding="utf-8") if f.exists() else f"No journal entry for {date}."

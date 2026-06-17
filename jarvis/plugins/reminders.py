"""
jarvis/plugins/reminders.py - Todo/reminder management with SQLite persistence.
"""
from __future__ import annotations

import logging
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from dateutil import parser as dateutil_parser

from ..core.activity import log_activity
from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.reminders")

_DB_PATH = Path.home() / ".jarvis_reminders.db"


class RemindersPlugin(Plugin):
    name = "reminders"

    def __init__(self):
        self._db_path = _DB_PATH
        self._ensure_db()

    def _ensure_db(self) -> None:
        """Create the reminders table if it doesn't exist."""
        try:
            conn = sqlite3.connect(self._db_path)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS reminders ("
                "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "  text TEXT NOT NULL,"
                "  due_date TEXT,"
                "  priority TEXT DEFAULT 'medium',"
                "  completed INTEGER DEFAULT 0,"
                "  created_at TEXT NOT NULL"
                ")"
            )
            conn.commit()
            conn.close()
        except sqlite3.Error as e:
            logger.error("Failed to create reminders DB: %s", e)

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "add_reminder",
                "description": "Add a new reminder or todo item. Use when user asks to add, set, or create a reminder or todo.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "The reminder or task text, e.g. 'call mom', 'buy groceries'.",
                        },
                        "due_date": {
                            "type": "string",
                            "description": "Optional due date/time in natural language, e.g. 'tomorrow at 3pm', 'next monday', '2025-06-01'. Leave empty for no deadline.",
                        },
                        "priority": {
                            "type": "string",
                            "enum": ["low", "medium", "high"],
                            "description": "Priority level, default medium.",
                            "default": "medium",
                        },
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "list_reminders",
                "description": "List all active (non-completed) reminders and todos.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "include_completed": {
                            "type": "boolean",
                            "description": "Include completed items in the list.",
                            "default": False,
                        },
                    },
                },
            },
            {
                "name": "complete_reminder",
                "description": "Mark a reminder as completed/done. Use when user says 'done', 'completed', 'finished' about a task.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {
                            "type": "integer",
                            "description": "The numeric ID of the reminder to complete.",
                        },
                    },
                    "required": ["id"],
                },
            },
            {
                "name": "delete_reminder",
                "description": "Delete a reminder by its ID. Use when user asks to delete or remove a reminder.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {
                            "type": "integer",
                            "description": "The numeric ID of the reminder to delete.",
                        },
                    },
                    "required": ["id"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "add_reminder":
                return self._add(
                    text=args["text"],
                    due_date=args.get("due_date") or "",
                    priority=args.get("priority", "medium"),
                )
            case "list_reminders":
                return self._list(include_completed=args.get("include_completed", False))
            case "complete_reminder":
                return self._complete(args["id"])
            case "delete_reminder":
                return self._delete(args["id"])
        return "Unknown reminder command."

    def _parse_relative_date(self, text: str) -> datetime | None:
        """Handle relative dates like 'tomorrow', 'today', 'next week'."""
        from datetime import timedelta

        now = datetime.now()
        lower = text.lower().strip()

        # tomorrow at X
        if lower.startswith("tomorrow"):
            base = now + timedelta(days=1)
            time_part = lower.replace("tomorrow", "").strip()
            if time_part:
                try:
                    t = dateutil_parser.parse(time_part)
                    return base.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                except Exception:
                    return base.replace(hour=9, minute=0, second=0, microsecond=0)
            return base.replace(hour=9, minute=0, second=0, microsecond=0)

        # today at X
        if lower.startswith("today"):
            if "at" in lower:
                time_part = lower.split("at", 1)[1].strip()
                try:
                    t = dateutil_parser.parse(time_part)
                    return now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                except Exception:
                    pass
            return None  # just "today" with no time — use dateutil fallback

        # next week
        if "next week" in lower:
            base = now + timedelta(weeks=1)
            time_part = lower.replace("next week", "").strip()
            if time_part:
                try:
                    t = dateutil_parser.parse(time_part)
                    return base.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                except Exception:
                    pass
            return base.replace(hour=9, minute=0, second=0, microsecond=0)

        # next monday (etc.)
        days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        for i, day in enumerate(days):
            if lower.startswith(f"next {day}"):
                current_weekday = now.weekday()
                target_weekday = i
                days_ahead = (target_weekday - current_weekday) % 7
                if days_ahead == 0:
                    days_ahead = 7  # next occurrence, not today
                base = now + timedelta(days=days_ahead)
                time_part = lower.replace(f"next {day}", "").strip()
                if time_part:
                    try:
                        t = dateutil_parser.parse(time_part)
                        return base.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                    except Exception:
                        pass
                return base.replace(hour=9, minute=0, second=0, microsecond=0)

        return None

    def _add(self, text: str, due_date: str, priority: str) -> str:
        parsed_due: str | None = None
        if due_date:
            # Try relative dates first
            rel = self._parse_relative_date(due_date)
            if rel:
                parsed_due = rel.isoformat()
            else:
                try:
                    dt = dateutil_parser.parse(due_date)
                    parsed_due = dt.isoformat()
                except Exception:
                    return f"Could not parse date '{due_date}'. Try something like 'tomorrow at 3pm' or 'next monday'."

        try:
            conn = self._conn()
            now = datetime.now().isoformat()
            conn.execute(
                "INSERT INTO reminders (text, due_date, priority, completed, created_at) VALUES (?, ?, ?, 0, ?)",
                (text, parsed_due, priority, now),
            )
            conn.commit()
            conn.close()
            due_str = f" due {due_date}" if due_date else ""
            log_activity("action", "completed", "add_reminder", f"Added reminder '{text}'.", {"due_date": parsed_due or "", "priority": priority})
            return f"Reminder added: '{text}'{due_str}."
        except sqlite3.Error as e:
            logger.error("Failed to add reminder: %s", e)
            return "Could not add reminder. Database error."

    def _list(self, include_completed: bool) -> str:
        try:
            conn = self._conn()
            query = "SELECT id, text, due_date, priority, completed FROM reminders"
            if not include_completed:
                query += " WHERE completed = 0"
            query += " ORDER BY completed ASC, priority DESC, created_at DESC"
            rows = conn.execute(query).fetchall()
            conn.close()

            if not rows:
                return "No reminders." if include_completed else "No active reminders."

            lines = []
            for i, (rid, text, due, priority, completed) in enumerate(rows, 1):
                done = "[x]" if completed else "[ ]"
                due_str = f" | due {due}" if due else ""
                lines.append(f"{i}. {done} {text} ({priority}){due_str} | ID:{rid}")

            total = len(rows)
            active = sum(1 for r in rows if not r[4])
            return f"{active} active, {total} total: " + " | ".join(lines)
        except sqlite3.Error as e:
            logger.error("Failed to list reminders: %s", e)
            return "Could not list reminders. Database error."

    def _complete(self, id: int) -> str:
        try:
            conn = self._conn()
            cur = conn.execute(
                "UPDATE reminders SET completed = 1 WHERE id = ?",
                (id,),
            )
            conn.commit()
            conn.close()
            if cur.rowcount == 0:
                return f"No reminder with ID {id}."
            log_activity("action", "completed", "complete_reminder", f"Marked reminder {id} complete.", {"id": id})
            return f"Reminder {id} marked as done."
        except sqlite3.Error as e:
            logger.error("Failed to complete reminder: %s", e)
            return "Could not complete reminder. Database error."

    def _delete(self, id: int) -> str:
        try:
            conn = self._conn()
            cur = conn.execute("DELETE FROM reminders WHERE id = ?", (id,))
            conn.commit()
            conn.close()
            if cur.rowcount == 0:
                return f"No reminder with ID {id}."
            log_activity("action", "completed", "delete_reminder", f"Deleted reminder {id}.", {"id": id})
            return f"Reminder {id} deleted."
        except sqlite3.Error as e:
            logger.error("Failed to delete reminder: %s", e)
            return "Could not delete reminder. Database error."

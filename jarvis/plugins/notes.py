"""
jarvis/plugins/notes.py - Note-taking integration.

Features:
  - Save notes to local files (Obsidian-compatible markdown)
  - Search through notes
  - Append to daily notes
  - Sync to Obsidian vault if configured

Setup:
  Set NOTES_PATH in .env to your Obsidian vault or any folder.
  Default: ~/jarvis_notes.md
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.activity import log_activity
from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.notes")


class NotesPlugin(Plugin):
    name = "notes"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "save_note",
                "description": (
                    "Save a note or thought. The note is appended to a dated section. "
                    "Use when user says 'note that', 'write this down', 'remember that', "
                    "'add a note', 'jot this down'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "content": {
                            "type": "string",
                            "description": "The note content to save",
                        },
                        "title": {
                            "type": "string",
                            "description": "Optional title/label for the note",
                        },
                    },
                    "required": ["content"],
                },
            },
            {
                "name": "search_notes",
                "description": "Search through saved notes for a keyword or topic.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Keyword or phrase to search for",
                        },
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_daily_note",
                "description": "Get all notes from today or a specific date.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "date": {
                            "type": "string",
                            "description": "Date in YYYY-MM-DD format, or 'today'. Defaults to today.",
                            "default": "today",
                        },
                    },
                },
            },
            {
                "name": "list_recent_notes",
                "description": "List recent notes from the past few days.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "days": {
                            "type": "integer",
                            "description": "Number of days to look back",
                            "default": 7,
                        },
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "save_note":
                return self._save_note(args["content"], args.get("title"))
            case "search_notes":
                return self._search(args["query"])
            case "get_daily_note":
                return self._get_daily(args.get("date", "today"))
            case "list_recent_notes":
                return self._recent(args.get("days", 7))
        return "Unknown notes command."

    def _get_notes_path(self) -> Path:
        """Get the notes file path."""
        notes_path = os.getenv("NOTES_PATH", "")
        if notes_path:
            p = Path(notes_path).expanduser()
            if not p.suffix:
                p = p / "jarvis_notes.md"
        else:
            # Default to ~/jarvis_notes.md
            p = Path.home() / "jarvis_notes.md"
        return p

    def _save_note(self, content: str, title: str | None = None) -> str:
        p = self._get_notes_path()
        p.parent.mkdir(parents=True, exist_ok=True)

        now = datetime.now()
        date_str = now.strftime("%Y-%m-%d")
        time_str = now.strftime("%H:%M")

        # Build note entry
        if title:
            entry = f"\n## [{time_str}] {title}\n{content}\n"
        else:
            entry = f"\n- [{time_str}] {content}\n"

        try:
            # Check if file exists and has today's section
            if p.exists():
                content = p.read_text(encoding="utf-8")
                today_marker = f"## {date_str}"
                if today_marker in content:
                    # Append to today's section
                    lines = content.split("\n")
                    for i, line in enumerate(lines):
                        if line.strip() == today_marker:
                            # Find end of today's section
                            insert_idx = i + 1
                            while insert_idx < len(lines) and not lines[insert_idx].startswith("## "):
                                insert_idx += 1
                            lines.insert(insert_idx, entry)
                            content = "\n".join(lines)
                            break
                    else:
                        content += entry
                else:
                    content += f"\n\n## {date_str}\n{entry}"
            else:
                content = f"## {date_str}\n{entry}"

            p.write_text(content, encoding="utf-8")
            logger.info("Note saved to %s", p)
            log_activity("action", "completed", "save_note", f"Saved note to {p.name}.", {"path": str(p)})

            if title:
                return f"Saved note '{title}' to {p.name}"
            return f"Saved note to {p.name}"

        except Exception as e:
            logger.error("Failed to save note: %s", e)
            return f"Could not save note: {e}"

    def _search(self, query: str) -> str:
        p = self._get_notes_path()
        if not p.exists():
            return "No notes found. Start by saying 'note that...' to save your first note."

        try:
            content = p.read_text(encoding="utf-8")
            lines = content.split("\n")
            matches = []
            current_date = None

            for i, line in enumerate(lines):
                if line.startswith("## "):
                    current_date = line.replace("## ", "").strip()
                elif query.lower() in line.lower():
                    matches.append(f"[{current_date or 'Unknown'}] {line.strip()}")

            if not matches:
                return f"No notes found matching '{query}'."

            # Deduplicate and limit
            unique = list(dict.fromkeys(matches))[:10]
            return f"Found {len(unique)} note(s) matching '{query}':\n\n" + "\n".join(unique)

        except Exception as e:
            logger.error("Failed to search notes: %s", e)
            return f"Could not search notes: {e}"

    def _get_daily(self, date: str) -> str:
        if date == "today":
            date = datetime.now().strftime("%Y-%m-%d")

        p = self._get_notes_path()
        if not p.exists():
            return "No notes found yet."

        try:
            content = p.read_text(encoding="utf-8")
            lines = content.split("\n")
            result_lines = []
            in_section = False

            for line in lines:
                if line.strip() == f"## {date}":
                    in_section = True
                    continue
                elif in_section and line.startswith("## "):
                    break
                elif in_section:
                    result_lines.append(line)

            if not result_lines:
                return f"No notes for {date}."

            return f"Notes for {date}:\n\n" + "\n".join(result_lines).strip()

        except Exception as e:
            return f"Could not read notes: {e}"

    def _recent(self, days: int) -> str:
        p = self._get_notes_path()
        if not p.exists():
            return "No notes found yet."

        try:
            content = p.read_text(encoding="utf-8")
            lines = content.split("\n")
            cutoff = datetime.now().timestamp() - (days * 86400)
            # Get dates from last N days
            recent_dates = set()
            for i, line in enumerate(lines):
                if line.startswith("## "):
                    try:
                        d = datetime.strptime(line.replace("## ", "").strip(), "%Y-%m-%d")
                        if d.timestamp() >= cutoff:
                            recent_dates.add(line.replace("## ", "").strip())
                    except ValueError:
                        pass

            if not recent_dates:
                return f"No notes in the last {days} days."

            # Get content for each date
            result = f"Notes from the last {days} days:\n\n"
            for d in sorted(recent_dates, reverse=True):
                day_notes = self._get_daily(d)
                if "No notes" not in day_notes:
                    result += day_notes + "\n\n"

            return result.strip()

        except Exception as e:
            return f"Could not read notes: {e}"

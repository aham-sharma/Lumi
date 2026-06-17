"""
jarvis/plugins/memory.py — Persistent memory (SQLite).

Jarvis can store and recall facts across sessions:
  "Remember that my project deadline is Friday"
  "What do you know about me?"
  "Forget my phone number"

Features:
  - remember_fact / recall_facts / forget_fact
  - learn_preference / get_preference / list_preferences (structured preferences)
  - add_contact / get_contact / list_contacts / delete_contact
  - Multi-user: switch_user / get_current_user / enroll_user
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.memory")
_DB_PATH = Path.home() / ".jarvis_memory.db"

# Preference categories for structured learning
PREFERENCE_CATEGORIES = [
    "communication",  # formal/informal, verbose/terse
    "work",           # job, projects, schedule
    "personal",       # name, location, timezone
    "habits",         # morning person, coffee preference
    "people",         # family, friends, colleagues
    "food",           # cuisines, dietary restrictions
    "music",          # genres, favorite artists
    "health",         # conditions, fitness goals
    "hobbies",        # interests, activities
    "preferences",    # UI, notifications, reminders
]

# Default user for single-user mode
_DEFAULT_USER_ID = "default"


class MemoryPlugin(Plugin):
    name = "memory"

    def __init__(self):
        try:
            self._conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    created_at TEXT
                )
            """)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS contacts (
                    name TEXT PRIMARY KEY,
                    phone TEXT NOT NULL,
                    label TEXT,
                    created_at TEXT
                )
            """)
            # Structured preferences (for learn command)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS preferences (
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    created_at TEXT,
                    updated_at TEXT,
                    PRIMARY KEY (user_id, category, key)
                )
            """)
            # Multi-user profiles (for voice ID)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    voice_profile TEXT,
                    created_at TEXT,
                    last_seen TEXT
                )
            """)
            # Current active user
            self._current_user = _DEFAULT_USER_ID
            self._conn.commit()
            logger.info("Memory DB ready at %s", _DB_PATH)
        except sqlite3.Error as e:
            logger.error("Failed to open memory DB: %s", e)
            self._conn = None

    # ── Plugin interface ───────────────────────────────────────────────────────
    def tools(self) -> list[dict]:
        return [
            {
                "name": "remember_fact",
                "description": "Store a fact or preference about the user for future sessions.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "key":   {"type": "string", "description": "Short label, e.g. 'project deadline'"},
                        "value": {"type": "string", "description": "The fact to store"},
                    },
                    "required": ["key", "value"],
                },
            },
            {
                "name": "recall_facts",
                "description": "Retrieve stored facts. Use when user asks 'what do you know about me' or similar.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Optional keyword to filter facts"},
                    },
                },
            },
            {
                "name": "forget_fact",
                "description": "Delete a stored fact by key.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string"},
                    },
                    "required": ["key"],
                },
            },
            {
                "name": "learn_preference",
                "description": (
                    "Store a structured user preference in a specific category. "
                    "Use when user says 'I prefer', 'my favorite is', "
                    "'I like', 'I hate', 'call me', 'I'm a', etc. "
                    "This is the primary tool for learning user preferences over time."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "enum": PREFERENCE_CATEGORIES,
                            "description": f"Category for the preference: {', '.join(PREFERENCE_CATEGORIES)}",
                        },
                        "key": {"type": "string", "description": "Preference name, e.g. 'coffee_brand', 'communication_style'"},
                        "value": {"type": "string", "description": "The preference value"},
                    },
                    "required": ["category", "key", "value"],
                },
            },
            {
                "name": "get_preference",
                "description": "Retrieve a specific preference by category and key.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string", "enum": PREFERENCE_CATEGORIES},
                        "key": {"type": "string"},
                    },
                    "required": ["category", "key"],
                },
            },
            {
                "name": "list_preferences",
                "description": "List all stored preferences for the current user, optionally filtered by category.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string", "enum": PREFERENCE_CATEGORIES, "description": "Optional category filter"},
                    },
                },
            },
            {
                "name": "forget_preference",
                "description": "Delete a specific preference by category and key.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string", "enum": PREFERENCE_CATEGORIES},
                        "key": {"type": "string"},
                    },
                    "required": ["category", "key"],
                },
            },
            {
                "name": "enroll_user",
                "description": (
                    "Enroll a new user profile for multi-user voice identification. "
                    "Say 'enroll [name]' during setup to create a voice profile. "
                    "Note: voice ID requires microphone access."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "User's display name, e.g. 'Alex', 'Mom'"},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "switch_user",
                "description": (
                    "Switch the active user profile. Use when a different person starts using Jarvis. "
                    "Say 'switch to [name]' or 'I'm [name]'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Name of the user to switch to"},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "get_current_user",
                "description": "Get the name of the currently active user profile.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "list_users",
                "description": "List all enrolled user profiles.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "add_contact",
                "description": (
                    "Save a contact's phone number so you can send them WhatsApp by name. "
                    "Use when user says 'save contact', 'add a contact', "
                    "'remember [name]'s number is [phone]'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Contact's name, e.g. 'mom', 'rahul', 'doctor'.",
                        },
                        "phone": {
                            "type": "string",
                            "description": "Phone number in E.164 format, e.g. +919876543210.",
                        },
                        "label": {
                            "type": "string",
                            "description": "Optional label like 'family', 'work', 'doctor'.",
                            "default": "",
                        },
                    },
                    "required": ["name", "phone"],
                },
            },
            {
                "name": "get_contact",
                "description": (
                    "Look up a contact's phone number by name. "
                    "Use when you need to find a contact's number."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Contact's name."},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "list_contacts",
                "description": "List all saved contacts with their phone numbers.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "delete_contact",
                "description": "Delete a saved contact by name.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                    },
                    "required": ["name"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "remember_fact":
            return self._remember(args["key"], args["value"])
        if tool_name == "recall_facts":
            return self._recall(args.get("query", ""))
        if tool_name == "forget_fact":
            return self._forget(args["key"])
        if tool_name == "learn_preference":
            return self._learn_pref(args["category"], args["key"], args["value"])
        if tool_name == "get_preference":
            return self._get_pref(args["category"], args["key"])
        if tool_name == "list_preferences":
            return self._list_prefs(args.get("category"))
        if tool_name == "forget_preference":
            return self._forget_pref(args["category"], args["key"])
        if tool_name == "enroll_user":
            return self._enroll_user(args["name"])
        if tool_name == "switch_user":
            return self._switch_user(args["name"])
        if tool_name == "get_current_user":
            return self._get_current_user()
        if tool_name == "list_users":
            return self._list_users()
        if tool_name == "add_contact":
            return self._add_contact(args["name"], args["phone"], args.get("label", ""))
        if tool_name == "get_contact":
            return self._get_contact_str(args["name"])
        if tool_name == "list_contacts":
            return self._list_contacts()
        if tool_name == "delete_contact":
            return self._delete_contact(args["name"])
        return "Unknown memory tool."

    # ── Internals ──────────────────────────────────────────────────────────────
    def _remember(self, key: str, value: str) -> str:
        if self._conn is None:
            return "Memory database unavailable."
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO facts (key, value, created_at) VALUES (?, ?, ?)",
                (key.lower().strip(), value, datetime.now().isoformat()),
            )
            self._conn.commit()
            return f"Got it — I've remembered: {key} = {value}"
        except sqlite3.Error as e:
            logger.error("Failed to remember fact: %s", e)
            return "Could not save to memory. Database error."

    def _recall(self, query: str) -> str:
        if self._conn is None:
            return "Memory database unavailable."
        try:
            if query:
                rows = self._conn.execute(
                    "SELECT key, value FROM facts WHERE key LIKE ? OR value LIKE ?",
                    (f"%{query}%", f"%{query}%"),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT key, value FROM facts").fetchall()
            if not rows:
                return "I don't have any stored facts yet."
            return "Here's what I know: " + "; ".join(f"{k}: {v}" for k, v in rows)
        except sqlite3.Error as e:
            logger.error("Failed to recall facts: %s", e)
            return "Could not retrieve from memory. Database error."

    def _forget(self, key: str) -> str:
        if self._conn is None:
            return "Memory database unavailable."
        try:
            self._conn.execute("DELETE FROM facts WHERE key = ?", (key.lower().strip(),))
            self._conn.commit()
            return f"Forgotten: {key}"
        except sqlite3.Error as e:
            logger.error("Failed to forget fact: %s", e)
            return "Could not delete from memory. Database error."

    # ── Structured Preferences (Learn command) ─────────────────────────────────
    def _learn_pref(self, category: str, key: str, value: str) -> str:
        """Store a structured preference in a category."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = self._current_user
        now = datetime.now().isoformat()
        try:
            # Check if exists for update timestamp
            existing = self._conn.execute(
                "SELECT created_at FROM preferences WHERE user_id=? AND category=? AND `key`=?",
                (uid, category, key)
            ).fetchone()

            if existing:
                self._conn.execute(
                    "UPDATE preferences SET value=?, updated_at=? WHERE user_id=? AND category=? AND `key`=?",
                    (value, now, uid, category, key)
                )
            else:
                self._conn.execute(
                    "INSERT INTO preferences (user_id, category, `key`, value, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (uid, category, key, value, now, now)
                )
            self._conn.commit()
            return f"Learned: {category}.{key} = {value}"
        except sqlite3.Error as e:
            logger.error("Failed to learn preference: %s", e)
            return "Could not save preference. Database error."

    def _get_pref(self, category: str, key: str) -> str:
        """Retrieve a specific preference."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = self._current_user
        try:
            row = self._conn.execute(
                "SELECT value FROM preferences WHERE user_id=? AND category=? AND `key`=?",
                (uid, category, key)
            ).fetchone()
            if row:
                return f"{category}.{key} = {row[0]}"
            return f"No preference found for {category}.{key}"
        except sqlite3.Error as e:
            logger.error("Failed to get preference: %s", e)
            return "Could not retrieve preference."

    def _list_prefs(self, category: str | None) -> str:
        """List all preferences, optionally filtered by category."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = self._current_user
        try:
            if category:
                rows = self._conn.execute(
                    "SELECT category, `key`, value FROM preferences WHERE user_id=? AND category=? ORDER BY category, `key`",
                    (uid, category)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT category, `key`, value FROM preferences WHERE user_id=? ORDER BY category, `key`",
                    (uid,)
                ).fetchall()

            if not rows:
                return "No preferences stored. Say 'learn my [topic] preference is [value]' to add one."

            # Group by category
            by_cat: dict[str, list] = {}
            for cat, k, v in rows:
                by_cat.setdefault(cat, []).append(f"{k}: {v}")

            lines = []
            for cat, items in by_cat.items():
                lines.append(f"[{cat}] " + ", ".join(items))
            return "Your preferences:\n" + "\n".join(lines)
        except sqlite3.Error as e:
            logger.error("Failed to list preferences: %s", e)
            return "Could not list preferences."

    def _forget_pref(self, category: str, key: str) -> str:
        """Delete a preference."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = self._current_user
        try:
            cur = self._conn.execute(
                "DELETE FROM preferences WHERE user_id=? AND category=? AND `key`=?",
                (uid, category, key)
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return f"No preference found for {category}.{key}"
            return f"Deleted preference: {category}.{key}"
        except sqlite3.Error as e:
            logger.error("Failed to forget preference: %s", e)
            return "Could not delete preference."

    # ── Multi-user ──────────────────────────────────────────────────────────────
    def _enroll_user(self, name: str) -> str:
        """Enroll a new user profile."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = name.lower().strip().replace(" ", "_")
        now = datetime.now().isoformat()
        try:
            # Check if already exists
            existing = self._conn.execute(
                "SELECT user_id FROM users WHERE user_id=?", (uid,)
            ).fetchone()
            if existing:
                # Just switch to them
                return self._switch_user(name)

            self._conn.execute(
                "INSERT INTO users (user_id, name, created_at, last_seen) VALUES (?, ?, ?, ?)",
                (uid, name, now, now)
            )
            self._conn.commit()
            self._current_user = uid
            return (
                f"User '{name}' enrolled and switched to. "
                f"Jarvis will now remember facts and preferences specifically for {name}. "
                f"Say 'I'm [name]' to switch profiles."
            )
        except sqlite3.Error as e:
            logger.error("Failed to enroll user: %s", e)
            return "Could not enroll user. Database error."

    def _switch_user(self, name: str) -> str:
        """Switch to a different user profile."""
        if self._conn is None:
            return "Memory database unavailable."
        uid = name.lower().strip().replace(" ", "_")

        # Handle default user specially (always exists)
        if uid == _DEFAULT_USER_ID:
            self._current_user = _DEFAULT_USER_ID
            context = self.get_context_for_prompt()
            if context:
                return f"Switched to default profile. Loaded: {context[:100]}..."
            return "Switched to default profile."

        try:
            row = self._conn.execute(
                "SELECT name FROM users WHERE user_id=?", (uid,)
            ).fetchone()
            if not row:
                # Try partial match
                rows = self._conn.execute(
                    "SELECT user_id, name FROM users WHERE name LIKE ?",
                    (f"%{name}%",)
                ).fetchall()
                if not rows:
                    return (
                        f"No user found named '{name}'. "
                        f"Say 'enroll {name}' to create a new profile."
                    )
                uid = rows[0][0]
                row = (rows[0][1],)

            self._current_user = uid
            now = datetime.now().isoformat()
            self._conn.execute("UPDATE users SET last_seen=? WHERE user_id=?", (now, uid))
            self._conn.commit()

            try:
                from ..core.ai import invalidate_system_prompt_cache
                invalidate_system_prompt_cache()
            except Exception:
                pass

            # Inject context for the new user
            context = self.get_context_for_prompt()
            if context:
                return (
                    f"Switched to {row[0]}'s profile. "
                    f"Loaded: {context[:100]}..."
                )
            return f"Switched to {row[0]}'s profile."
        except sqlite3.Error as e:
            logger.error("Failed to switch user: %s", e)
            return "Could not switch user."

    def _get_current_user(self) -> str:
        """Get the currently active user name."""
        if self._conn is None:
            return "default"
        try:
            row = self._conn.execute(
                "SELECT name FROM users WHERE user_id=?", (self._current_user,)
            ).fetchone()
            return row[0] if row else "default"
        except sqlite3.Error:
            return "default"

    def _list_users(self) -> str:
        """List all enrolled users."""
        if self._conn is None:
            return "Memory database unavailable."
        try:
            rows = self._conn.execute(
                "SELECT name, last_seen FROM users ORDER BY name"
            ).fetchall()
            if not rows:
                return "No users enrolled. Say 'enroll [name]' to add one."
            lines = [f"- {name}" + (f" (last seen: {last})" if last else "") for name, last in rows]
            current = self._get_current_user()
            return "Enrolled users:\n" + "\n".join(lines) + f"\n\nCurrent: {current}"
        except sqlite3.Error as e:
            logger.error("Failed to list users: %s", e)
            return "Could not list users."

    def _add_contact(self, name: str, phone: str, label: str) -> str:
        """Save a contact by name for WhatsApp lookups."""
        import re
        clean = re.sub(r'^whatsapp:', '', phone.strip())
        if not re.match(r'^\+[1-9]\d{9,14}$', clean):
            return f"Invalid phone format '{phone}'. Use E.164: +919876543210"
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO contacts (name, phone, label, created_at) VALUES (?, ?, ?, ?)",
                (name.lower().strip(), clean, label.strip(), datetime.now().isoformat()),
            )
            self._conn.commit()
            return f"Contact saved: {name} -> {clean}{' (' + label + ')' if label else ''}"
        except sqlite3.Error as e:
            logger.error("Failed to add contact: %s", e)
            return "Could not save contact. Database error."

    def _get_contact(self, name: str) -> tuple[str, str] | tuple[None, None]:
        """Return (phone, label) for a contact name, or (None, None) if not found. Case-insensitive."""
        if self._conn is None:
            return None, None
        try:
            rows = self._conn.execute(
                "SELECT phone, label FROM contacts WHERE name = ?",
                (name.lower().strip(),),
            ).fetchall()
            if rows:
                return rows[0][0], rows[0][1]
            # Partial match
            rows = self._conn.execute(
                "SELECT phone, label FROM contacts WHERE name LIKE ?",
                (f"%{name.lower()}%",),
            ).fetchall()
            if rows:
                return rows[0][0], rows[0][1]
            return None, None
        except sqlite3.Error as e:
            logger.error("Failed to get contact: %s", e)
            return None, None

    def _get_contact_str(self, name: str) -> str:
        phone, label = self._get_contact(name)
        if not phone:
            return f"No contact found for '{name}'. Say 'add contact [name] [phone]' to save one."
        return f"{name}: {phone}{' (' + label + ')' if label else ''}"

    def _list_contacts(self) -> str:
        if self._conn is None:
            return "Memory database unavailable."
        try:
            rows = self._conn.execute("SELECT name, phone, label FROM contacts ORDER BY name").fetchall()
            if not rows:
                return "No contacts saved. Say 'add contact [name] [phone]' to save one."
            lines = [f"{name}: {phone}{' (' + label + ')' if label else ''}" for name, phone, label in rows]
            return "Saved contacts:\n" + "\n".join(lines)
        except sqlite3.Error as e:
            logger.error("Failed to list contacts: %s", e)
            return "Could not list contacts."

    def _delete_contact(self, name: str) -> str:
        if self._conn is None:
            return "Memory database unavailable."
        try:
            cur = self._conn.execute("DELETE FROM contacts WHERE name = ?", (name.lower().strip(),))
            self._conn.commit()
            if cur.rowcount == 0:
                return f"No contact named '{name}'."
            return f"Contact '{name}' deleted."
        except sqlite3.Error as e:
            logger.error("Failed to delete contact: %s", e)
            return "Could not delete contact."

    def update_fact(self, key: str, value: str) -> str:
        return self._remember(key, value)

    def delete_fact(self, key: str) -> str:
        return self._forget(key)

    def update_preference(self, category: str, key: str, value: str) -> str:
        return self._learn_pref(category, key, value)

    def delete_preference(self, category: str, key: str) -> str:
        return self._forget_pref(category, key)

    def update_contact(self, name: str, phone: str, label: str = "") -> str:
        return self._add_contact(name, phone, label)

    def export_snapshot(self) -> dict[str, Any]:
        """Return structured memory data for dashboard/export use."""
        if self._conn is None:
            return {
                "current_user": "default",
                "facts": [],
                "preferences": {},
                "contacts": [],
            }
        try:
            uid = self._current_user
            facts = [
                {"key": key, "value": value}
                for key, value in self._conn.execute(
                    "SELECT key, value FROM facts ORDER BY key"
                ).fetchall()
            ]
            pref_rows = self._conn.execute(
                "SELECT category, `key`, value FROM preferences WHERE user_id=? ORDER BY category, `key`",
                (uid,)
            ).fetchall()
            preferences: dict[str, list[dict[str, str]]] = {}
            for category, key, value in pref_rows:
                preferences.setdefault(category, []).append({"key": key, "value": value})
            contacts = [
                {"name": name, "phone": phone, "label": label or ""}
                for name, phone, label in self._conn.execute(
                    "SELECT name, phone, label FROM contacts ORDER BY name"
                ).fetchall()
            ]
            return {
                "current_user": self._get_current_user(),
                "facts": facts,
                "preferences": preferences,
                "contacts": contacts,
            }
        except sqlite3.Error as e:
            logger.error("Failed to export memory snapshot: %s", e)
            return {
                "current_user": self._get_current_user(),
                "facts": [],
                "preferences": {},
                "contacts": [],
                "error": str(e),
            }

    def search_snapshot(self, query: str) -> dict[str, Any]:
        """Search structured memory for a free-text query."""
        snapshot = self.export_snapshot()
        q = query.lower().strip()
        if not q:
            return snapshot

        facts = [item for item in snapshot["facts"] if q in item["key"].lower() or q in item["value"].lower()]
        preferences: dict[str, list[dict[str, str]]] = {}
        for category, items in snapshot["preferences"].items():
            matched = [item for item in items if q in item["key"].lower() or q in item["value"].lower()]
            if matched:
                preferences[category] = matched
        contacts = [
            item for item in snapshot["contacts"]
            if q in item["name"].lower() or q in item["phone"].lower() or q in item["label"].lower()
        ]
        return {
            "current_user": snapshot["current_user"],
            "facts": facts,
            "preferences": preferences,
            "contacts": contacts,
        }

    def get_context_for_prompt(self) -> str:
        """Inject stored facts and preferences into the system prompt for context."""
        if self._conn is None:
            return ""
        try:
            uid = self._current_user
            parts = []

            # Facts
            fact_rows = self._conn.execute(
                "SELECT key, value FROM facts"
            ).fetchall()
            if fact_rows:
                lines = "\n".join(f"- {k}: {v}" for k, v in fact_rows)
                parts.append(f"Known facts about the user:\n{lines}")

            # Preferences (show most recently updated first)
            pref_rows = self._conn.execute(
                "SELECT category, `key`, value FROM preferences WHERE user_id=? ORDER BY updated_at DESC",
                (uid,)
            ).fetchall()
            if pref_rows:
                by_cat: dict[str, list] = {}
                for cat, k, v in pref_rows:
                    by_cat.setdefault(cat, []).append(f"{k}: {v}")
                lines = "\n".join(f"  [{cat}] " + ", ".join(items) for cat, items in by_cat.items())
                parts.append(f"User preferences:\n{lines}")

            if not parts:
                return ""
            return "\n\n" + "\n\n".join(parts)
        except sqlite3.Error as e:
            logger.error("Failed to get context for prompt: %s", e)
            return ""

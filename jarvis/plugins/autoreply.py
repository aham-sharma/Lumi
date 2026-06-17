"""
jarvis/plugins/autoreply.py — WhatsApp auto-reply rules, scheduled & broadcast messages.

Features:
  - Auto-reply when incoming WhatsApp matches a keyword rule
  - Schedule messages for future delivery
  - Broadcast to contact groups
  - Cancel scheduled messages

Webhook endpoint: POST /api/whatsapp/incoming
  Configure Twilio to call this URL when inbound messages arrive.

Persistence: ~/.jarvis/autoreply_rules.json, ~/.jarvis/scheduled_messages.json
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from dateutil import parser as dateutil_parser

from ..core.config import cfg
from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.autoreply")

_RULES_PATH = Path.home() / ".jarvis" / "autoreply_rules.json"
_MSGS_PATH  = Path.home() / ".jarvis" / "scheduled_messages.json"
_scheduler_lock = threading.Lock()
_scheduled_timers: dict[str, threading.Timer] = {}


def _ensure_dir():
    Path.home() / ".jarvis" / ".touch"  # ensures ~/.jarvis exists
    Path.home() / ".jarvis" / "autoreply_rules.json"  # ensure parent dir
    _RULES_PATH.parent.mkdir(parents=True, exist_ok=True)


# ── Rules persistence ──────────────────────────────────────────────────────────

def _load_rules() -> dict[str, dict]:
    _ensure_dir()
    if not _RULES_PATH.exists():
        return {}
    try:
        return json.loads(_RULES_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to load autoreply rules: %s", e)
        return {}


def _save_rules(rules: dict[str, dict]) -> None:
    _ensure_dir()
    try:
        _RULES_PATH.write_text(json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.error("Failed to save autoreply rules: %s", e)


# ── Scheduled messages persistence ─────────────────────────────────────────────

def _load_scheduled() -> list[dict]:
    _ensure_dir()
    if not _MSGS_PATH.exists():
        return []
    try:
        return json.loads(_MSGS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to load scheduled messages: %s", e)
        return []


def _save_scheduled(msgs: list[dict]) -> None:
    _ensure_dir()
    try:
        _MSGS_PATH.write_text(json.dumps(msgs, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        logger.error("Failed to save scheduled messages: %s", e)


# ── WhatsApp send (via messaging.py) ───────────────────────────────────────────

def _send_wa(phone: str, message: str) -> str:
    """
    Send WhatsApp using the messaging plugin's _send_whatsapp_from_args.
    Supports name lookup and uses the circuit breaker from messaging.py.
    """
    import re

    # Try name lookup if not an E.164 number
    phone_stripped = phone.strip()
    if not re.match(r'^\+[1-9]', phone_stripped):
        from .memory import MemoryPlugin
        looked_up, _ = MemoryPlugin()._get_contact(phone_stripped)
        if looked_up:
            phone_stripped = looked_up
            logger.info("Resolved contact '%s' to %s", phone, looked_up)
        else:
            logger.warning("Unknown contact '%s' in scheduled message", phone)
            return f"Unknown contact: {phone_stripped}"

    # Delegate to messaging plugin's internal send (uses circuit breaker + client)
    from .messaging import MessagingPlugin
    try:
        mp = MessagingPlugin()
        return mp._whatsapp(phone_stripped, message, confirm=True)
    except Exception as e:
        logger.exception("Autoreply WhatsApp send failed")
        return f"WhatsApp failed: {e}"


# ── Scheduled message scheduler ───────────────────────────────────────────────

def _schedule_message(msg_id: str, phone: str, message: str, send_at: float) -> None:
    """Schedule a single message to be sent at send_at (unix timestamp)."""
    delay = send_at - time.time()
    if delay <= 0:
        result = _send_wa(phone, message)
        logger.info("Immediate send %s -> %s: %s", msg_id, phone, result)
        return

    def _fire():
        with _scheduler_lock:
            result = _send_wa(phone, message)
            logger.info("Scheduled send %s -> %s: %s", msg_id, phone, result)
            # Remove from persisted list
            msgs = _load_scheduled()
            msgs = [m for m in msgs if m.get("id") != msg_id]
            _save_scheduled(msgs)
            # Cancel any lingering timer ref
            _scheduled_timers.pop(msg_id, None)

    with _scheduler_lock:
        timer = threading.Timer(delay, _fire)
        timer.daemon = True
        _scheduled_timers[msg_id] = timer
        timer.start()


def _reschedule_all() -> None:
    """Reschedule all pending messages on startup."""
    msgs = _load_scheduled()
    now = time.time()
    for m in msgs:
        send_at = m.get("send_at", 0)
        if send_at > now:
            _schedule_message(m["id"], m["phone"], m["message"], send_at)
        else:
            # already due — send now
            _schedule_message(m["id"], m["phone"], m["message"], now)


# ── Incoming webhook handler ───────────────────────────────────────────────────

def _handle_incoming(form_data: dict[str, Any]) -> dict:
    """
    Called by the dashboard webhook when Twilio posts an inbound message.
    form_data: dict with 'From' and 'Body' keys (Twilio webhook format).
    Returns a dict with 'status_code' and 'body' for the HTTP response.
    """
    from_number = str(form_data.get("From", ""))
    body = str(form_data.get("Body", "")).strip()

    if not from_number or not body:
        return {"status_code": 200, "body": ""}

    # Normalize: remove whatsapp: prefix
    clean_from = from_number.replace("whatsapp:", "")

    logger.info("Incoming WhatsApp from %s: %r", clean_from, body)

    rules = _load_rules()
    for rule_name, rule in rules.items():
        if not rule.get("enabled", True):
            continue
        keyword = rule.get("keyword", "").lower()
        reply = rule.get("reply_message", "")
        if keyword and keyword in body.lower():
            logger.info("Auto-reply rule '%s' matched. Replying to %s.", rule_name, clean_from)
            result = _send_wa(clean_from, reply)
            logger.info("Auto-reply result: %s", result)
            return {"status_code": 200, "body": ""}

    logger.debug("No autoreply rule matched for: %r", body)
    return {"status_code": 200, "body": ""}


# ── Plugin ────────────────────────────────────────────────────────────────────

class AutoreplyPlugin(Plugin):
    name = "autoreply"

    def startup(self):
        # Reschedule any messages that were due while Jarvis was offline
        threading.Thread(target=_reschedule_all, daemon=True).start()

    def tools(self) -> list[dict]:
        return [
            {
                "name": "set_autoreply",
                "description": (
                    "Create or update an auto-reply rule for WhatsApp. "
                    "When someone sends a message matching the keyword, Jarvis auto-replies. "
                    "Use when user says 'set auto-reply', 'create autoreply', "
                    "'when someone texts X respond with Y'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "rule_name": {
                            "type": "string",
                            "description": "Unique name for this rule, e.g. 'driving', 'meeting', 'out-of-office'.",
                        },
                        "keyword": {
                            "type": "string",
                            "description": "Word or phrase to match in the incoming message (case-insensitive). E.g. 'meeting', 'call', 'urgent'.",
                        },
                        "reply_message": {
                            "type": "string",
                            "description": "The auto-reply message to send back.",
                        },
                        "enabled": {
                            "type": "boolean",
                            "description": "Whether the rule is active. Default True.",
                            "default": True,
                        },
                    },
                    "required": ["rule_name", "keyword", "reply_message"],
                },
            },
            {
                "name": "list_autoreplies",
                "description": "List all auto-reply rules and their status.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "delete_autoreply",
                "description": "Delete an auto-reply rule by name.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "rule_name": {"type": "string", "description": "Name of the rule to delete."},
                    },
                    "required": ["rule_name"],
                },
            },
            {
                "name": "schedule_whatsapp",
                "description": (
                    "Schedule a WhatsApp message for future delivery. "
                    "Use when user says 'send this at X', 'schedule a message', "
                    "'remind me to text someone later'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "phone": {
                            "type": "string",
                            "description": "Phone number in E.164 format, e.g. +919876543210.",
                        },
                        "message": {"type": "string", "description": "Message to send."},
                        "send_at": {
                            "type": "string",
                            "description": "When to send — natural language or ISO datetime. E.g. 'tomorrow at 9am', '2026-03-27 14:00', 'in 2 hours'.",
                        },
                    },
                    "required": ["phone", "message", "send_at"],
                },
            },
            {
                "name": "send_broadcast",
                "description": (
                    "Send the same WhatsApp message to all contacts in a named group. "
                    "Groups are defined in config.yaml under autoreply.groups."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "group_name": {
                            "type": "string",
                            "description": "Name of the contact group from config, e.g. 'family', 'work', 'emergency'.",
                        },
                        "message": {"type": "string"},
                        "confirm": {
                            "type": "boolean",
                            "description": "Must be true to actually send. Default False.",
                            "default": False,
                        },
                    },
                    "required": ["group_name", "message"],
                },
            },
            {
                "name": "get_scheduled_messages",
                "description": "List all pending scheduled WhatsApp messages.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "cancel_scheduled_message",
                "description": "Cancel a pending scheduled message by its ID.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "The message ID to cancel."},
                    },
                    "required": ["id"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "set_autoreply":
                return self._set_rule(
                    args["rule_name"],
                    args["keyword"],
                    args["reply_message"],
                    args.get("enabled", True),
                )
            case "list_autoreplies":
                return self._list_rules()
            case "delete_autoreply":
                return self._delete_rule(args["rule_name"])
            case "schedule_whatsapp":
                return self._schedule(args["phone"], args["message"], args["send_at"])
            case "send_broadcast":
                return self._broadcast(args["group_name"], args["message"], args.get("confirm", False))
            case "get_scheduled_messages":
                return self._list_scheduled()
            case "cancel_scheduled_message":
                return self._cancel_scheduled(args["id"])
        return "Unknown autoreply command."

    def _set_rule(self, rule_name: str, keyword: str, reply_message: str, enabled: bool) -> str:
        if not keyword.strip():
            return "Keyword cannot be empty."
        if not reply_message.strip():
            return "Reply message cannot be empty."

        rules = _load_rules()
        rules[rule_name] = {
            "keyword": keyword.strip().lower(),
            "reply_message": reply_message.strip(),
            "enabled": enabled,
        }
        _save_rules(rules)
        status = "enabled" if enabled else "disabled"
        return f"Auto-reply rule '{rule_name}' ({status}): when someone texts '{keyword}', reply: '{reply_message}'."

    def _list_rules(self) -> str:
        rules = _load_rules()
        if not rules:
            return "No auto-reply rules set. Say 'set autoreply' to create one."

        lines = []
        for name, rule in rules.items():
            status = "ON" if rule.get("enabled", True) else "OFF"
            lines.append(f"  [{status}] '{rule['keyword']}' → '{rule['reply_message']}' (name: {name})")
        return "Auto-reply rules:\n" + "\n".join(lines)

    def _delete_rule(self, rule_name: str) -> str:
        rules = _load_rules()
        if rule_name not in rules:
            return f"No rule named '{rule_name}'."
        del rules[rule_name]
        _save_rules(rules)
        return f"Rule '{rule_name}' deleted."

    def _schedule(self, phone: str, message: str, send_at: str) -> str:
        from .messaging import _validate_phone_e164
        is_valid, clean = _validate_phone_e164(phone)
        if not is_valid:
            return f"Invalid phone number '{phone}'. Use E.164 format: +919876543210"

        # Parse the datetime
        send_dt = _parse_schedule_time(send_at)
        if send_dt is None:
            return f"Could not parse '{send_at}'. Try 'tomorrow at 9am' or '2026-03-27 14:00'."

        if send_dt.timestamp() <= time.time():
            return f"That time is in the past: {send_at}. Pick a future time."

        if len(message) > 1600:
            return f"Message too long ({len(message)} chars). Max 1600."

        msg_id = str(uuid.uuid4())[:8]
        entry = {
            "id": msg_id,
            "phone": clean,
            "message": message,
            "send_at": send_dt.timestamp(),
            "created_at": datetime.now().isoformat(),
        }

        msgs = _load_scheduled()
        msgs.append(entry)
        _save_scheduled(msgs)

        _schedule_message(msg_id, clean, message, send_dt.timestamp())

        friendly = send_dt.strftime("%b %d %Y at %I:%M %p")
        return f"Message to {clean} scheduled for {friendly}. ID: {msg_id}"

    def _broadcast(self, group_name: str, message: str, confirm: bool) -> str:
        groups: dict[str, list[str]] = cfg.get("autoreply", "groups", default={})
        contacts = groups.get(group_name, [])

        if not contacts:
            return (
                f"Unknown group '{group_name}'. "
                f"Available groups: {', '.join(groups.keys()) or 'none'}. "
                f"Define groups in config.yaml under autoreply.groups."
            )

        if len(message) > 1600:
            return f"Message too long ({len(message)} chars). Max 1600."

        if not confirm:
            n = len(contacts)
            preview = message[:50] + ('...' if len(message) > 50 else '')
            return (
                f"Ready to send to {n} contacts in '{group_name}': '{preview}'. "
                "Say 'yes' to confirm."
            )

        results = []
        for phone in contacts:
            r = _send_wa(phone, message)
            results.append(f"{phone}: {r}")

        ok = sum(1 for r in results if "sent" in r.lower())
        return f"Broadcast to {group_name}: {ok}/{len(contacts)} sent.\n" + "\n".join(results)

    def _list_scheduled(self) -> str:
        msgs = _load_scheduled()
        if not msgs:
            return "No scheduled messages."

        now = time.time()
        lines = []
        for m in msgs:
            send_at = m.get("send_at", 0)
            dt = datetime.fromtimestamp(send_at)
            friendly = dt.strftime("%b %d %Y at %I:%M %p")
            status = "DUE NOW" if send_at <= now else friendly
            lines.append(f"  [{m['id']}] {m['phone']}: {m['message'][:40]}... ({status})")
        return "Scheduled messages:\n" + "\n".join(lines)

    def _cancel_scheduled(self, msg_id: str) -> str:
        # Cancel timer if running
        with _scheduler_lock:
            timer = _scheduled_timers.pop(msg_id, None)
            if timer:
                timer.cancel()

        # Remove from persisted list
        msgs = _load_scheduled()
        before = len(msgs)
        msgs = [m for m in msgs if m.get("id") != msg_id]
        _save_scheduled(msgs)

        if len(msgs) == before:
            return f"No scheduled message with ID '{msg_id}'."
        return f"Scheduled message {msg_id} cancelled."


def _parse_schedule_time(text: str) -> datetime | None:
    """Parse natural language datetime like 'tomorrow at 9am', 'in 2 hours', '2026-03-27 14:00'."""
    now = datetime.now()
    lower = text.lower().strip()

    # "in X hours/minutes"
    import re as _re
    hours_match = _re.search(r'in\s+(\d+)\s+hour', lower)
    if hours_match:
        from datetime import timedelta
        hours = int(hours_match.group(1))
        return now + timedelta(hours=hours)

    mins_match = _re.search(r'in\s+(\d+)\s+min', lower)
    if mins_match:
        from datetime import timedelta
        mins = int(mins_match.group(1))
        return now + timedelta(minutes=mins)

    # Try dateutil parser first
    try:
        return dateutil_parser.parse(text, fuzzy=True)
    except Exception:
        pass

    # Relative patterns
    from datetime import timedelta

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

    if lower.startswith("today at "):
        try:
            t = dateutil_parser.parse(lower.replace("today at ", ""))
            return now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        except Exception:
            pass

    if lower.startswith("in "):
        # already handled above
        pass

    # Fallback: let dateutil try the whole string
    try:
        return dateutil_parser.parse(text)
    except Exception:
        return None

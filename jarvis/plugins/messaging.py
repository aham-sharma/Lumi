"""
jarvis/plugins/messaging.py — WhatsApp (Twilio), Telegram Bot, and ntfy push.

WhatsApp: pip install twilio
          Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM in .env
          Get Account SID and Auth Token from: https://console.twilio.com
          TWILIO_WHATSAPP_FROM is your Twilio WhatsApp number (e.g. whatsapp:+14155238886)
          IMPORTANT: Recipients must send "join <sandbox-code>" to your Twilio number first

Telegram: Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env
          Create a bot via @BotFather, send it a message, then get chat ID from:
          https://api.telegram.org/bot<TOKEN>/getUpdates
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

import requests

from ..core.activity import log_activity
from ..core.approvals import enqueue_approval, register_approval_handler
from ..core.plugin import Plugin
from ..core.permissions import enforce_confirmation
from ..core.reliability import CircuitBreaker

logger = logging.getLogger("jarvis.messaging")

_twilio_lock = threading.Lock()
_twilio_client = None
_twilio_circuit_state = "closed"
_twilio_failure_count = 0
_twilio_last_failure = 0.0

# Constants
MAX_TWILIO_FAILURES = 5
CIRCUIT_TIMEOUT_SECONDS = 60
_twilio_breaker = CircuitBreaker(
    name="WhatsApp service",
    failure_threshold=MAX_TWILIO_FAILURES,
    recovery_timeout=CIRCUIT_TIMEOUT_SECONDS,
)


def _sync_twilio_breaker_state() -> None:
    """Keep legacy module globals aligned with the shared circuit breaker."""
    global _twilio_circuit_state, _twilio_failure_count, _twilio_last_failure
    _twilio_circuit_state = _twilio_breaker.state
    _twilio_failure_count = _twilio_breaker.failure_count
    _twilio_last_failure = _twilio_breaker.last_failure


def _check_twilio_circuit() -> tuple[bool, str]:
    """Check if circuit breaker allows the request."""
    global _twilio_circuit_state, _twilio_failure_count, _twilio_last_failure

    _twilio_breaker.state = _twilio_circuit_state
    _twilio_breaker.failure_count = _twilio_failure_count
    _twilio_breaker.last_failure = _twilio_last_failure
    allowed, error = _twilio_breaker.allow_request()
    _sync_twilio_breaker_state()
    if not allowed:
        return False, error
    return True, ""


def _twilio_success():
    """Record successful Twilio call."""
    _twilio_breaker.record_success()
    _sync_twilio_breaker_state()


def _twilio_failure():
    """Record failed Twilio call."""
    _twilio_breaker.record_failure()
    _sync_twilio_breaker_state()


def _validate_phone_e164(phone: str) -> tuple[bool, str]:
    """
    Validate E.164 phone number format.
    Returns (is_valid, cleaned_number)
    """
    # Remove whatsapp: prefix if present
    clean = phone.replace("whatsapp:", "")

    # E.164 format: + followed by 10-15 digits
    pattern = r'^\+[1-9]\d{9,14}$'
    if not re.match(pattern, clean):
        return False, clean

    return True, clean


def _format_whatsapp_address(phone: str) -> tuple[bool, str]:
    """Normalize a phone number into Twilio's whatsapp:+E164 address format."""
    is_valid, clean_phone = _validate_phone_e164(phone)
    if not is_valid:
        return False, clean_phone
    return True, f"whatsapp:{clean_phone}"


def _get_twilio_client() -> tuple[Any, str]:
    """Get cached Twilio client or create new one. Thread-safe."""
    global _twilio_client

    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()

    if not account_sid or not auth_token:
        return None, "Twilio not configured. Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in .env"

    try:
        from twilio.rest import Client as TwilioClient
    except ImportError:
        return None, "twilio not installed. Run: pip install twilio"

    with _twilio_lock:
        if _twilio_client is None:
            _twilio_client = TwilioClient(account_sid, auth_token)
            logger.info("Twilio client initialized")
        return _twilio_client, ""


class MessagingPlugin(Plugin):
    name = "messaging"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "send_whatsapp",
                "description": (
                    "Send a WhatsApp message to a phone number. "
                    "Can also send images, videos, or documents. "
                    "Requires confirm=true to execute. "
                    "IMPORTANT: Recipient must first send 'join <sandbox-code>' to your "
                    "Twilio WhatsApp number to receive messages. Trial accounts require pre-registration."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "phone": {
                            "type": "string",
                            "description": "Phone number in E.164 format, e.g. +919876543210 (required + and country code)",
                        },
                        "message": {"type": "string", "description": "Message to send (max 1600 chars)"},
                        "media_url": {
                            "type": "string",
                            "description": "Optional URL to send media (image, video, or document)",
                        },
                        "confirm": {
                            "type": "boolean",
                            "description": "Must be true to send. Prevents accidental WhatsApp messages.",
                            "default": False,
                        },
                    },
                    "required": ["phone", "message"],
                },
            },
            {
                "name": "send_telegram",
                "description": "Send a Telegram message to your configured chat. Requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "message": {"type": "string"},
                        "chat_id": {"type": "string", "description": "Override chat ID (optional)"},
                        "confirm": {
                            "type": "boolean",
                            "description": "Set true to confirm sending a Telegram message.",
                            "default": False,
                        },
                    },
                    "required": ["message"],
                },
            },
            {
                "name": "push_notification",
                "description": "Send a push notification to your phone via ntfy.sh.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "message": {"type": "string"},
                        "priority": {"type": "string", "enum": ["low", "default", "high", "urgent"], "default": "default"},
                        "confirm": {
                            "type": "boolean",
                            "description": "Set true to confirm sending a push notification when required by policy.",
                            "default": False,
                        },
                    },
                    "required": ["message"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "send_whatsapp":
                return self._whatsapp(
                    args["phone"],
                    args["message"],
                    args.get("confirm", False),
                    args.get("media_url"),
                )
            case "send_telegram":
                return self._telegram(args["message"], args.get("chat_id"), args.get("confirm", False))
            case "push_notification":
                return self._ntfy(
                    args.get("title", "Jarvis"),
                    args["message"],
                    args.get("priority", "default"),
                    args.get("confirm", False),
                )
        return "Unknown messaging command."

    def _lookup_contact(self, name: str) -> tuple[str, str] | tuple[None, None]:
        """Look up a contact by name from the memory DB. Returns (phone, label) or (None, None)."""
        try:
            from ..core.state import state
            from ..plugins.memory import MemoryPlugin
            mp = MemoryPlugin()
            return mp._get_contact(name)
        except Exception:
            return None, None

    def _whatsapp(self, phone: str, message: str, confirm: bool, media_url: str | None = None, approved_via_queue: bool = False) -> str:
        # Try name lookup if phone looks like a name, not a number
        phone_clean = phone.strip()
        if not re.match(r'^\+[1-9]', phone_clean):
            phone_clean, _ = self._lookup_contact(phone_clean)
            if not phone_clean:
                return (
                    f"Unknown contact '{phone}'. "
                    "Save a number first: 'remember [name]'s number is +919876543210', "
                    "or use a phone number directly in E.164 format."
                )

        from_number = os.getenv("TWILIO_WHATSAPP_FROM", "").strip()
        if not from_number:
            return (
                "Twilio WhatsApp not configured. Set TWILIO_WHATSAPP_FROM in .env. "
                "Get credentials at https://console.twilio.com"
            )

        # Validate phone number
        is_valid, clean_phone = _validate_phone_e164(phone_clean)
        if not is_valid:
            return (
                f"Invalid phone number '{phone_clean}'. "
                "Please use E.164 format: +[country code][number], e.g. +919876543210"
            )

        is_valid_from, from_whatsapp = _format_whatsapp_address(from_number)
        if not is_valid_from:
            return (
                f"Invalid TWILIO_WHATSAPP_FROM value '{from_number}'. "
                "Please use E.164 format, e.g. +14155238886"
            )

        # Validate message length (Twilio limit)
        if len(message) > 1600:
            return f"Message too long ({len(message)} chars). Maximum is 1600 characters."

        # Build preview with media info
        preview = message[:50] + ('...' if len(message) > 50 else '')
        if media_url:
            preview += f" [Media: {media_url[:30]}...]"

        action_preview = f"send a WhatsApp message to {clean_phone}: '{preview}'"
        if not approved_via_queue:
            allowed, response = enforce_confirmation("send_whatsapp", confirm, preview=action_preview)
            if not allowed:
                approval_id = enqueue_approval(
                    "send_whatsapp",
                    action_preview,
                    payload={
                        "phone": phone,
                        "message": message,
                        "media_url": media_url,
                    },
                )
                return (
                    response
                    + f" Approval ID: {approval_id}\n\n"
                    "NOTE: The recipient must first send 'join <sandbox-code>' to your "
                    f"Twilio WhatsApp number ({from_number}) to receive messages."
                )

        # Check circuit breaker BEFORE getting client
        can_proceed, error = _check_twilio_circuit()
        if not can_proceed:
            return f"WhatsApp temporarily unavailable. {error}"

        # Get cached client
        client, error = _get_twilio_client()
        if not client:
            _twilio_failure()
            return error

        # Normalize numbers
        _, to = _format_whatsapp_address(clean_phone)

        try:
            from twilio.base.exceptions import TwilioRestException

            log_activity("action", "running", "send_whatsapp", action_preview, {"phone": clean_phone})
            # Build message parameters
            msg_params = {
                "body": message,
                "from_": from_whatsapp,
                "to": to,
            }

            # Add media if provided
            if media_url:
                msg_params["media_url"] = [media_url]

            msg = client.messages.create(**msg_params)

            _twilio_success()
            logger.info("WhatsApp message sent to %s (SID: %s)", clean_phone, msg.sid)
            log_activity("action", "completed", "send_whatsapp", f"WhatsApp message sent to {clean_phone}.", {"phone": clean_phone, "sid": msg.sid})

            # Return success with sandbox reminder
            return (
                f"WhatsApp message sent to {clean_phone}. "
                f"Message SID: {msg.sid}. "
                "If the recipient doesn't receive it, they may need to send "
                f"'join <sandbox-code>' to {from_number} first."
            )

        except TwilioRestException as e:
            _twilio_failure()
            logger.error("Twilio error: %s (code %s)", e.msg, e.code)

            # Provide helpful error messages
            if e.code == 21211:
                return f"Invalid phone number: {clean_phone}. Check the format."
            elif e.code == 21606:
                return f"The number {clean_phone} is not a valid WhatsApp number."
            elif e.code == 63007:
                return (
                    "Twilio could not find a WhatsApp channel for the configured sender. "
                    "Check TWILIO_WHATSAPP_FROM and make sure it matches your approved Twilio WhatsApp number."
                )
            elif e.code == 63016:
                return (
                    f"Sandbox restriction: The recipient {clean_phone} must first send "
                    f"'join <sandbox-code>' to {from_number}."
                )
            elif e.code == 21610:
                return f"Message cannot be sent to {clean_phone}. The recipient may have opted out."
            else:
                return f"WhatsApp failed: {e.msg} (code {e.code})"

        except Exception as e:
            _twilio_failure()
            logger.exception("WhatsApp send failed")
            return f"WhatsApp failed: {str(e)[:100]}"

    def _telegram(self, message: str, chat_id: str | None, confirm: bool, approved_via_queue: bool = False) -> str:
        token = os.getenv("TELEGRAM_BOT_TOKEN")
        chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID")
        if not token or not chat_id:
            return "Telegram not configured. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env."

        # Validate message
        if len(message) > 4096:
            return f"Message too long ({len(message)} chars). Telegram limit is 4096 characters."

        preview = f"send a Telegram message to chat {chat_id}"
        if not approved_via_queue:
            allowed, response = enforce_confirmation("send_telegram", confirm, preview=preview)
            if not allowed:
                approval_id = enqueue_approval(
                    "send_telegram",
                    preview,
                    payload={"message": message, "chat_id": chat_id},
                )
                return f"{response} Approval ID: {approval_id}"

        try:
            log_activity("action", "running", "send_telegram", preview, {"chat_id": chat_id})
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": message},
                timeout=10,
            )
            data = r.json()

            if r.status_code == 200:
                log_activity("action", "completed", "send_telegram", "Telegram message sent.", {"chat_id": chat_id})
                return "Telegram message sent."
            elif data.get("error_code") == 404:
                return "Telegram failed: Bot token invalid or bot not found."
            elif data.get("error_code") == 400:
                return f"Telegram failed: {data.get('description', 'Bad request')}"
            else:
                return f"Telegram failed: {data.get('description', r.text[:100])}"

        except requests.Timeout:
            return "Telegram timeout. Check your internet connection."
        except Exception as e:
            return f"Telegram error: {e}"

    def _ntfy(self, title: str, message: str, priority: str, confirm: bool, approved_via_queue: bool = False) -> str:
        from ..core.config import cfg

        topic = cfg.get("notifications", "ntfy_topic", default="")
        if not topic:
            return "ntfy topic not set. Add ntfy_topic to config.yaml and install the ntfy app."

        # Validate inputs
        if len(message) > 4000:
            return f"Message too long ({len(message)} chars). ntfy limit is 4000 characters."

        valid_priorities = {"low", "default", "high", "urgent"}
        if priority not in valid_priorities:
            priority = "default"

        preview = f"send a push notification to topic {topic}"
        if not approved_via_queue:
            allowed, response = enforce_confirmation("push_notification", confirm, preview=preview)
            if not allowed:
                approval_id = enqueue_approval(
                    "push_notification",
                    preview,
                    payload={"title": title, "message": message, "priority": priority},
                )
                return f"{response} Approval ID: {approval_id}"

        try:
            log_activity("action", "running", "push_notification", preview, {"topic": topic})
            r = requests.post(
                f"https://ntfy.sh/{topic}",
                data=message.encode("utf-8"),
                headers={"Title": title, "Priority": priority},
                timeout=10,
            )

            if r.status_code == 200:
                log_activity("action", "completed", "push_notification", "Push notification sent.", {"topic": topic})
                return "Push notification sent."
            elif r.status_code == 404:
                return f"ntfy topic '{topic}' not found."
            elif r.status_code == 429:
                return "ntfy rate limit hit. Please wait before sending more notifications."
            else:
                return f"ntfy failed: HTTP {r.status_code}"

        except requests.Timeout:
            return "ntfy timeout. Check your internet connection."
        except Exception as e:
            return f"Push notification error: {e}"


def _execute_approved_whatsapp(payload: dict[str, Any]) -> str:
    plugin = MessagingPlugin()
    return plugin._whatsapp(
        payload["phone"],
        payload["message"],
        True,
        payload.get("media_url"),
        approved_via_queue=True,
    )


def _execute_approved_telegram(payload: dict[str, Any]) -> str:
    plugin = MessagingPlugin()
    return plugin._telegram(
        payload["message"],
        payload.get("chat_id"),
        True,
        approved_via_queue=True,
    )


def _execute_approved_notification(payload: dict[str, Any]) -> str:
    plugin = MessagingPlugin()
    return plugin._ntfy(
        payload.get("title", "Jarvis"),
        payload["message"],
        payload.get("priority", "default"),
        True,
        approved_via_queue=True,
    )


register_approval_handler("send_whatsapp", _execute_approved_whatsapp)
register_approval_handler("send_telegram", _execute_approved_telegram)
register_approval_handler("push_notification", _execute_approved_notification)

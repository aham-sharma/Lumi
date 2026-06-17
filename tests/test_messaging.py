"""
Unit tests for jarvis.plugins.messaging module.
"""
import os
import time
from unittest.mock import MagicMock, patch

import pytest


class TestValidatePhoneE164:
    """Tests for phone number E.164 validation."""

    def test_valid_e164_indian(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("+919876543210") == (True, "+919876543210")

    def test_valid_e164_with_whatsapp_prefix(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("whatsapp:+919876543210") == (True, "+919876543210")

    def test_valid_e164_us(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("+14155552671") == (True, "+14155552671")

    def test_invalid_no_plus(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("919876543210") == (False, "919876543210")

    def test_invalid_too_short(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("+12345") == (False, "+12345")

    def test_invalid_letters(self):
        from jarvis.plugins.messaging import _validate_phone_e164
        assert _validate_phone_e164("+91ABCDEF") == (False, "+91ABCDEF")


class TestCircuitBreaker:
    """Tests for the Twilio circuit breaker."""

    def test_circuit_allows_request_when_closed(self):
        from jarvis.plugins.messaging import _check_twilio_circuit, _twilio_circuit_state
        # Reset state
        import jarvis.plugins.messaging as msg_module
        msg_module._twilio_circuit_state = "closed"
        msg_module._twilio_failure_count = 0

        allowed, error = _check_twilio_circuit()
        assert allowed is True
        assert error == ""

    def test_circuit_blocks_request_when_open(self):
        from jarvis.plugins.messaging import _check_twilio_circuit
        import jarvis.plugins.messaging as msg_module

        # Force circuit open
        msg_module._twilio_circuit_state = "open"
        msg_module._twilio_last_failure = time.time()

        allowed, error = _check_twilio_circuit()
        assert allowed is False
        assert "circuit open" in error

    def test_circuit_half_open_after_timeout(self):
        from jarvis.plugins.messaging import _check_twilio_circuit
        import jarvis.plugins.messaging as msg_module

        # Force circuit open with old timestamp (past timeout)
        msg_module._twilio_circuit_state = "open"
        msg_module._twilio_last_failure = time.time() - 120  # 2 minutes ago > 60s timeout
        msg_module._twilio_failure_count = 5

        allowed, error = _check_twilio_circuit()
        assert allowed is True

    def test_twilio_failure_increments_count(self):
        import jarvis.plugins.messaging as msg_module
        msg_module._twilio_circuit_state = "closed"
        msg_module._twilio_failure_count = 0

        msg_module._twilio_failure()
        assert msg_module._twilio_failure_count == 1

    def test_twilio_success_resets_circuit(self):
        import jarvis.plugins.messaging as msg_module
        msg_module._twilio_circuit_state = "half-open"
        msg_module._twilio_failure_count = 3

        msg_module._twilio_success()
        assert msg_module._twilio_circuit_state == "closed"
        assert msg_module._twilio_failure_count == 0


class TestMessagingPluginTools:
    """Tests for messaging plugin tool definitions."""

    def test_send_whatsapp_tool_schema(self):
        from jarvis.plugins.messaging import MessagingPlugin
        mp = MessagingPlugin()
        tools = mp.tools()

        wa_tool = next(t for t in tools if t["name"] == "send_whatsapp")
        assert "phone" in wa_tool["input_schema"]["properties"]
        assert "message" in wa_tool["input_schema"]["properties"]
        assert "confirm" in wa_tool["input_schema"]["properties"]
        assert wa_tool["input_schema"]["required"] == ["phone", "message"]

    def test_send_telegram_tool_schema(self):
        from jarvis.plugins.messaging import MessagingPlugin
        mp = MessagingPlugin()
        tools = mp.tools()

        tg_tool = next(t for t in tools if t["name"] == "send_telegram")
        assert "message" in tg_tool["input_schema"]["properties"]
        assert "confirm" in tg_tool["input_schema"]["properties"]

    def test_push_notification_tool_schema(self):
        from jarvis.plugins.messaging import MessagingPlugin
        mp = MessagingPlugin()
        tools = mp.tools()

        nt_tool = next(t for t in tools if t["name"] == "push_notification")
        assert "message" in nt_tool["input_schema"]["properties"]
        assert "priority" in nt_tool["input_schema"]["properties"]
        assert "confirm" in nt_tool["input_schema"]["properties"]

    def test_send_whatsapp_confirm_guard(self):
        """Without confirm=true, should return a confirmation request, not send."""
        from jarvis.plugins.messaging import MessagingPlugin
        mp = MessagingPlugin()

        # Patch to avoid actual Twilio call
        with patch.dict(os.environ, {"TWILIO_ACCOUNT_SID": "test", "TWILIO_AUTH_TOKEN": "test", "TWILIO_WHATSAPP_FROM": "+14155238886"}):
            with patch("jarvis.plugins.messaging._get_twilio_client") as mock_client:
                result = mp.run("send_whatsapp", {
                    "phone": "+919876543210",
                    "message": "Hello",
                    "confirm": False,
                })

        assert "confirm" in result.lower() or "say 'yes'" in result.lower()


class TestMessagingRun:
    """Tests for MessagingPlugin.run() method routing."""

    def test_unknown_tool_returns_error(self):
        from jarvis.plugins.messaging import MessagingPlugin
        mp = MessagingPlugin()
        result = mp.run("nonexistent_tool", {})
        assert "Unknown" in result

    def test_send_whatsapp_missing_env_returns_error(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin
        monkeypatch.delenv("TWILIO_ACCOUNT_SID", raising=False)
        monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
        monkeypatch.delenv("TWILIO_WHATSAPP_FROM", raising=False)

        mp = MessagingPlugin()
        result = mp.run("send_whatsapp", {
            "phone": "+919876543210",
            "message": "Hello",
            "confirm": True,
        })
        assert "not configured" in result.lower() or "not set" in result.lower()

    def test_send_whatsapp_resolved_contact_uses_clean_number(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin

        monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "+14155238886")
        mp = MessagingPlugin()

        with patch.object(mp, "_lookup_contact", return_value=("+919876543210", "Alice")):
            result = mp._whatsapp("Alice", "Hello", confirm=False)

        assert "+919876543210" in result
        assert "invalid phone number" not in result.lower()

    def test_send_telegram_requires_confirmation_by_policy(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin

        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        mp = MessagingPlugin()

        result = mp._telegram("hello", None, confirm=False)

        assert "confirm=true" in result.lower()

    def test_send_whatsapp_creates_approval_id_when_not_confirmed(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin

        monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "+14155238886")
        mp = MessagingPlugin()

        with patch("jarvis.plugins.messaging.enqueue_approval", return_value="abc123"):
            result = mp._whatsapp("+919876543210", "Hello", confirm=False)

        assert "Approval ID: abc123" in result

    def test_send_whatsapp_formats_from_and_to_as_whatsapp_addresses(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin

        monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "+14155238886")
        mp = MessagingPlugin()
        mock_message = MagicMock(sid="SM123")
        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_message

        with patch("jarvis.plugins.messaging._get_twilio_client", return_value=(mock_client, "")):
            result = mp._whatsapp("+919876543210", "Hello", confirm=True)

        assert "sent" in result.lower()
        mock_client.messages.create.assert_called_once_with(
            body="Hello",
            from_="whatsapp:+14155238886",
            to="whatsapp:+919876543210",
        )

    def test_send_whatsapp_rejects_invalid_twilio_whatsapp_from(self, monkeypatch):
        from jarvis.plugins.messaging import MessagingPlugin

        monkeypatch.setenv("TWILIO_WHATSAPP_FROM", "14155238886")
        mp = MessagingPlugin()

        result = mp._whatsapp("+919876543210", "Hello", confirm=True)

        assert "Invalid TWILIO_WHATSAPP_FROM value" in result
